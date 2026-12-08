import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier

import aftercare
import partial_returns as partial
from aftercare_web import offline_model


def open_db(path):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    return db


def draft(session, quantity=1, order="T301", line="L1"):
    return session.call("draft_partial_return", {
        "order_id": order, "line_id": line, "quantity": quantity, "reason": "申请退货",
    })


class PartialReturnTests(unittest.TestCase):
    def setUp(self):
        self.db = open_db(":memory:")
        self.addCleanup(self.db.close)
        aftercare.setup(self.db)
        aftercare.demo(self.db)
        partial.seed(self.db)
        self.customer = aftercare.Session(self.db, "demo")

    def test_search_clarification_and_two_separate_refunds(self):
        conversation = aftercare.Conversation(self.customer, offline_model())
        turn = conversation.run_turn("上个月买了两件，想退一件")
        self.assertIn("多笔候选", turn["message"])
        self.assertIsNone(conversation.draft)
        self.assertEqual({row["id"] for row in turn["receipts"][0]["result"]}, {"T301", "T302"})
        conversation.select_order("T301")
        conversation.run_turn("想退一件")
        first = conversation.draft
        self.assertEqual(first["amount_cents"], 7500)
        conversation.revise_partial(first["id"], 2)
        self.assertEqual(conversation.draft["amount_cents"], 15000)
        with self.assertRaisesRegex(ValueError, "草稿已失效"):
            conversation.confirm(first["id"])
        conversation.revise_partial(conversation.draft["id"], 1)
        draft_id = conversation.draft["id"]
        self.assertEqual(self.db.execute("SELECT count(*) FROM tickets").fetchone()[0], 0)
        receipt = conversation.confirm(draft_id)
        self.assertEqual(conversation.confirm(draft_id)["id"], receipt["id"])
        for attempt in range(2):
            if attempt:
                draft(self.customer)
                receipt = self.customer.confirm(self.customer.pending.id)
            with self.assertRaisesRegex(ValueError, "尚未批准"):
                aftercare.finance(self.db, "refund", receipt["id"])
            aftercare.finance(self.db, "approve", receipt["id"])
            result = aftercare.finance(self.db, "refund", receipt["id"])
            self.assertEqual(result["amount"], "75.00")
            self.assertEqual(aftercare.finance(self.db, "refund", receipt["id"]), result)
        self.assertEqual([r["amount"] for r in self.db.execute("SELECT amount FROM ledger")], ["75.00", "75.00"])
        with self.assertRaisesRegex(ValueError, "剩余可退数量"):
            draft(self.customer)
        self.assertEqual(len(self.customer.call("progress", {"order_id": "T301"})["applications"]), 2)
        other = aftercare.Session(self.db, "other")
        self.assertEqual(other.call("search_orders", {"period": "last_month", "brand": "青禾"}), [])
        for name in ("lookup", "progress"):
            with self.assertRaisesRegex(ValueError, "没有这笔"):
                other.call(name, {"order_id": "T301"})
        with self.assertRaisesRegex(ValueError, "没有这笔"):
            draft(other)

    def test_tail_cent_and_reject_or_withdraw_release_reserved_quota(self):
        with self.db:
            self.db.execute("UPDATE order_lines SET paid_cents=15001 WHERE order_id='T301'")
            self.db.execute("UPDATE orders SET paid='150.01' WHERE id='T301'")
        def confirm(quantity):
            draft(self.customer, quantity)
            return self.customer.confirm(self.customer.pending.id)
        rejected = confirm(2)
        with self.assertRaisesRegex(ValueError, "剩余可退"):
            draft(self.customer)
        aftercare.finance(self.db, "reject", rejected["id"])
        withdrawn = confirm(2)
        self.customer.withdraw(withdrawn["id"])
        first, second = confirm(1), confirm(1)
        self.assertEqual((first["amount_cents"], second["amount_cents"]), (7500, 7501))
        for ticket in (first, second):
            aftercare.finance(self.db, "approve", ticket["id"])
            aftercare.finance(self.db, "refund", ticket["id"])
        self.assertEqual([r[0] for r in self.db.execute("SELECT amount FROM ledger ORDER BY ticket")], ["75.00", "75.01"])

    def test_recheck_terms_and_unallocated_legacy_order_goes_to_manual(self):
        draft(self.customer)
        first_id = self.customer.pending.id
        with self.db:
            self.db.execute("UPDATE order_lines SET paid_cents=16000 WHERE order_id='T301'")
            self.db.execute("UPDATE orders SET paid='160.00' WHERE id='T301'")
        with self.assertRaisesRegex(ValueError, "重新起草"):
            self.customer.confirm(first_id)
        draft(self.customer)
        receipt = self.customer.confirm(self.customer.pending.id)
        aftercare.finance(self.db, "approve", receipt["id"])
        with self.db:
            self.db.execute("UPDATE orders SET shipping='运输中' WHERE id='T301'")
        with self.assertRaisesRegex(ValueError, "人工核实"):
            aftercare.finance(self.db, "refund", receipt["id"])
        manual = draft(self.customer, order="T102", line=None)
        self.assertIsNone(manual["amount_cents"])
        receipt = self.customer.confirm(self.customer.pending.id)
        self.assertEqual(receipt["status"], partial.MANUAL)
        with self.assertRaisesRegex(ValueError, "人工核实"):
            aftercare.finance(self.db, "approve", receipt["id"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM ledger").fetchone()[0], 0)

    def test_all_search_filters_and_invalid_inputs(self):
        start, end = partial.last_month()
        rows = self.customer.call("search_orders", {"start_date": start.isoformat(), "end_date": end.isoformat(),
                                                   "brand": "青禾", "category": "背包", "quantity": 2})
        self.assertEqual({row["id"] for row in rows}, {"T301", "T302"})
        self.assertEqual(self.customer.call("search_orders", {"brand": "其他"}), [])
        for value in (0, -1, True, "1"):
            with self.assertRaisesRegex(ValueError, "正整数"):
                draft(self.customer, value)

    def test_multiple_lines_require_selection_and_isolate_amounts(self):
        with self.db:
            self.db.execute("UPDATE orders SET paid='180.00' WHERE id='T301'")
            self.db.execute(
                "INSERT INTO order_lines VALUES ('T301','L2','钱包','青禾','配件',1,3000,'CNY',1)"
            )
        with self.assertRaisesRegex(ValueError, "请先确认要退的商品行"):
            draft(self.customer, line=None)
        draft(self.customer, line="L2")
        wallet = self.customer.confirm(self.customer.pending.id)
        self.assertEqual(wallet["amount_cents"], 3000)
        self.assertEqual(draft(self.customer, line="L1")["amount_cents"], 7500)


class PartialStorageTests(unittest.TestCase):
    def new_path(self):
        with tempfile.NamedTemporaryFile(suffix=".sqlite") as temp:
            path = Path(temp.name)
        self.addCleanup(path.unlink, missing_ok=True)
        return path

    def test_parallel_replay_and_parallel_distinct_requests(self):
        path = self.new_path()
        with closing(open_db(path)) as db:
            aftercare.setup(db)
            partial.seed(db)
            first = aftercare.Session(db, "demo")
            left, right = aftercare.Session(db, "demo"), aftercare.Session(db, "demo")
            draft(first, 2)
            draft(left, 2, "T302")
            draft(right, 2, "T302")

        def race(*drafts):
            ready = Barrier(len(drafts))
            def submit(pending):
                with closing(open_db(path)) as db:
                    session = aftercare.Session(db, "demo")
                    session.pending = pending
                    ready.wait(timeout=5)
                    try:
                        return session.confirm(pending.id)
                    except ValueError as error:
                        return str(error)
            with ThreadPoolExecutor(len(drafts)) as pool:
                return list(pool.map(submit, drafts))

        duplicate = race(first.pending, first.pending)
        self.assertEqual(duplicate[0]["id"], duplicate[1]["id"])
        competing = race(left.pending, right.pending)
        self.assertEqual(sum(isinstance(item, dict) for item in competing), 1)
        self.assertIn("剩余可退", next(item for item in competing if isinstance(item, str)))
        with closing(open_db(path)) as db:
            rows = db.execute("SELECT order_id,quantity,amount_cents FROM tickets ORDER BY order_id").fetchall()
            self.assertEqual(list(map(tuple, rows)), [("T301", 2, 15000), ("T302", 2, 15000)])

    def test_legacy_copy_preserves_source_and_full_refund_blocks_partial(self):
        original, destination = self.new_path(), self.new_path()
        with closing(open_db(original)) as db:
            db.executescript("""
                CREATE TABLE orders(id TEXT PRIMARY KEY,customer TEXT,title TEXT,status TEXT,shipping TEXT,carrier TEXT,paid TEXT);
                CREATE TABLE tickets(id INTEGER PRIMARY KEY,order_id TEXT UNIQUE,reason TEXT,status TEXT);
                CREATE TABLE ledger(ticket INTEGER PRIMARY KEY,amount TEXT);
                INSERT INTO orders VALUES ('OLD','demo','旧订单','已发货','已签收',NULL,'150.00');
                INSERT INTO tickets VALUES (9,'OLD','历史申请','模拟退款已登记');
                INSERT INTO ledger VALUES (9,'150.00');
            """)
        old_bytes = original.read_bytes()
        aftercare.migrate_copy(original, destination)
        self.assertEqual(original.read_bytes(), old_bytes)
        with closing(open_db(destination)) as db:
            session = aftercare.Session(db, "demo")
            self.assertEqual(session.call("progress", {"order_id": "OLD"})["refund_amount"], "150.00")
            with self.assertRaisesRegex(ValueError, "全部可退额度"):
                draft(session, order="OLD", line=None)
            self.assertEqual(aftercare.finance(db, "report", None)[0]["id"], 9)
            self.assertEqual(tuple(db.execute("SELECT ticket,amount FROM ledger").fetchone()), (9, "150.00"))
