"""P3 source checks and merchant reconciliation against the shared ledger."""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import aftercare
import catalog
from aftercare_web import offline_model


class CatalogTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = Path(directory.name) / "demo.sqlite"
        self.db = sqlite3.connect(self.database)
        self.addCleanup(self.db.close)
        aftercare.setup(self.db)
        catalog.seed(self.db)

    def test_catalog_receipts_respect_sources_and_turn_has_no_writes(self):
        self.db.execute("UPDATE catalog_products SET policy='虚构无来源政策' WHERE id='P502'")
        conversation = aftercare.Conversation(aftercare.Session(self.db, "demo"), offline_model())
        turn = conversation.run_turn("比较青禾通勤包与远山轻行包")
        self.assertEqual([receipt["tool"] for receipt in turn["receipts"]], ["list_products", "compare_products"])
        first, second = turn["receipts"][-1]["result"]["products"]
        self.assertEqual((first["capacity_l"], second["capacity_l"]), (16, 22))
        self.assertEqual(first["policy_source"], "虚构店铺规则 QH-R1")
        self.assertIsNone(second["weight_g"])
        self.assertNotIn("policy", second)
        with self.assertRaisesRegex(ValueError, "不同"):
            catalog.compare(self.db, "P501", "P501")
        self.db.execute("UPDATE catalog_products SET source='' WHERE id='P502'")
        self.assertEqual([item["id"] for item in catalog.list_products(self.db)], ["P501"])
        with self.assertRaisesRegex(ValueError, "找不到"):
            catalog.compare(self.db, "P501", "P502")
        self.assertIsNone(conversation.draft)
        self.assertEqual(self.db.execute("SELECT count(*) FROM tickets").fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM ledger").fetchone()[0], 0)

    def test_merchant_reconciles_unique_orders_and_actual_refunds_by_shop(self):
        def ticket(customer, order_id, quantity=None):
            session = aftercare.Session(self.db, customer)
            args = {"order_id": order_id, "reason": "演示退货"}
            if quantity is None:
                session.call("draft_ticket", args)
            else:
                session.call("draft_partial_return", dict(args, line_id="L1", quantity=quantity))
            return session.confirm(session.pending.id)["id"]

        def summary(shop):
            return aftercare.read_merchant_summary(self.database, shop)

        a = ticket("demo", "T501")
        b = ticket("demo", "T503")
        aftercare.finance(self.db, "approve", a)
        aftercare.finance(self.db, "approve", b)
        self.assertEqual(summary("shop-a")["refunded_cents"], 0)
        self.assertEqual(summary("shop-b")["refunded_cents"], 0)
        aftercare.finance(self.db, "refund", a)
        aftercare.finance(self.db, "refund", b)
        for _ in range(2):
            partial = ticket("other", "T502", 1)
            aftercare.finance(self.db, "approve", partial)
            aftercare.finance(self.db, "refund", partial)
            aftercare.finance(self.db, "refund", partial)
        catalog.seed(self.db)
        self.db.execute("INSERT INTO orders VALUES ('OLD','demo','未映射旧单','已发货',NULL,NULL,'999.00')")
        self.db.commit()
        before = self.database.read_bytes()
        self.assertEqual(summary("shop-a"), {"shop": "青禾演示店", "currency": "CNY", "order_count": 2,
                         "paid_cents": 27900, "refund_count": 3, "refunded_cents": 27900})
        self.assertEqual(summary("shop-b"), {"shop": "远山演示店", "currency": "CNY", "order_count": 1,
                         "paid_cents": 23900, "refund_count": 1, "refunded_cents": 23900})
        with self.assertRaisesRegex(ValueError, "没有可查询"):
            summary("unknown")
        self.assertEqual(before, self.database.read_bytes())
        self.assertNotIn("merchant-brief", aftercare.TOOLS)

    def test_seed_preserves_colliding_legacy_order(self):
        with closing(sqlite3.connect(":memory:")) as db:
            aftercare.setup(db)
            db.execute("INSERT INTO orders VALUES ('T502','legacy','旧单','已发货',NULL,NULL,'999.00')")
            db.commit()
            with self.assertRaisesRegex(ValueError, "无法确认店铺归属"):
                catalog.seed(db)
            self.assertEqual(db.execute("SELECT id,customer FROM orders").fetchone()[:], ("T502", "legacy"))
            for table in ("catalog_products", "demo_shop_orders", "demo_shops"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
