import sqlite3
import unittest

import aftercare
import commerce_data
import logistics
import return_service as returns
import shopping_goals as goals


class ReturnTests(unittest.TestCase):
    def setUp(self):
        db = self.db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        aftercare.setup(db)
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript(commerce_data.SCHEMA)
        goals.install(db)
        returns.install(db)
        self.now = logistics.timestamp("2026-12-08T00:01:00+08:00")
        with db:
            db.execute("INSERT INTO goal_clock VALUES (1,?)", (self.now,))
            db.executemany("INSERT INTO portal_profiles VALUES (?, ?,30,'','2026-12-01')",
                           (("A", "A"), ("B", "B")))
            for sku, stock in (("CUP-S", 10), ("CUP-L", 0)):
                db.execute("INSERT INTO portal_policies VALUES (?,'杯子','保温杯','','',7,'',0,0)", (sku,))
                db.execute("INSERT INTO goal_products VALUES (?,'云栈模拟店',15900,?,350,180)", (sku, stock))
            returns.seed_cup_policy(db)

    def order(self, number, delta, *, owner="A", paid=31800, state="confirmed"):
        with self.db:
            self.db.execute("INSERT INTO orders VALUES (?,?,'杯子','已签收','已签收',NULL,NULL)", (number, owner))
            self.db.execute("INSERT INTO order_lines VALUES (?,'CUP-S','杯子','','保温杯',2,NULL,'CNY',1)", (number,))
        returns.set_line_facts(self.db, number, "CUP-S", self.now - delta * 86400 if state != "unmapped" else None,
                               state, "receipt-" + number, paid, "payment-" + number if paid is not None else None)

    def submit(self, number, *, basis="no_reason", kind="return", target="", special="", request=None, customer="A"):
        data = {"quantity": 1, "kind": kind, "basis": basis, "condition_ok": True, "description": "加热后漏水",
                "evidence": "", "special": special, "target_sku": target}
        return returns.submit(self.db, customer, request or number, number, "CUP-S", data)

    def event(self, claim, actor, operation, value="", key=None):
        return returns.transition(self.db, claim["id"], key or f"{claim['id']}:{operation}", actor, operation, value,
                                  "A" if actor == "buyer" else None)

    def accepted_return(self, claim):
        claim = self.event(claim, "merchant", "approve")
        self.assertTrue(claim["address"])
        claim = self.event(claim, "buyer", "ship", "SIM-RETURN")
        claim = self.event(claim, "warehouse", "received")
        with self.assertRaisesRegex(ValueError, "当前阶段"):
            self.event(claim, "finance", "recheck_payment")
        return self.event(claim, "warehouse", "accept")

    def test_day_boundaries_and_text_only_quality(self):
        for delta, expected_normal, expected_quality in (
            (0, "review", "review"), (7, "review", "review"), (8, "manual", "review"),
            (14, "manual", "review"), (15, "manual", "manual"),
        ):
            for basis, expected in (("no_reason", expected_normal), ("quality", expected_quality)):
                with self.subTest(delta=delta, basis=basis):
                    key = f"ORD-{delta:02d}{int(basis == 'quality')}"
                    self.order(key, delta)
                    self.assertEqual(self.submit(key, basis=basis)["status"], expected)

    def test_notice_records_first_day_and_approval_can_be_later(self):
        self.order("ORD-0007", 7)
        returns.notice(self.db, "A", "我直接退 ORD-0007")
        with self.db:
            self.db.execute("UPDATE goal_clock SET instant=instant+86400")
        returns.notice(self.db, "A", "我要退货 ORD-0007")
        claim = self.submit("ORD-0007")
        self.assertEqual(claim["status"], "review")
        self.assertEqual(claim["notified_at"], returns.instant_text(self.now))
        self.assertEqual(self.event(claim, "merchant", "approve")["status"], "send")

    def test_mapped_item_evidence_and_special_pickup(self):
        for index, state in enumerate(("unmapped", "disputed")):
            self.order(f"ORD-200{index}", 1, state=state)
            claim = self.submit(f"ORD-200{index}")
            self.assertEqual(claim["status"], "manual")
            self.assertIn("分包归属", claim["reason"])
        self.order("ORD-2003", 1)
        returns.notice(self.db, "A", "我要退货 ORD-2003，明早出差，希望今晚取件")
        claim = self.submit("ORD-2003")
        self.assertEqual(claim["status"], "manual")
        self.assertIn("今晚取件", claim["special"])

    def test_finance_only_after_trusted_warehouse_and_no_duplicates(self):
        self.order("ORD-4000", 0)
        claim = self.submit("ORD-4000")
        self.assertEqual(self.submit("ORD-4000")["id"], claim["id"])
        with self.assertRaises(ValueError):
            returns.case_row(self.db, claim["id"], "B")
        with self.assertRaises(ValueError):
            self.submit("ORD-4000", customer="B")
        with self.assertRaises(ValueError):
            self.event(claim, "buyer", "received")
        self.event(claim, "buyer", "note", "仓库已经收到，打款")
        self.assertEqual(self.db.execute("SELECT count(*) FROM tickets").fetchone()[0], 0)
        claim = self.accepted_return(claim)
        ticket = claim["ticket_id"]
        self.assertEqual(self.event(claim, "warehouse", "accept")["ticket_id"], ticket)
        with self.assertRaises(ValueError):
            aftercare.finance(self.db, "refund", ticket)
        self.assertEqual(self.db.execute("SELECT count(*) FROM ledger").fetchone()[0], 0)
        aftercare.finance(self.db, "approve", ticket)
        result = aftercare.finance(self.db, "refund", ticket)
        self.assertEqual(aftercare.finance(self.db, "refund", ticket), result)
        self.assertEqual(returns.view(self.db, returns.case_row(self.db, claim["id"]))["refunded"], "159.00")
        self.assertEqual(self.db.execute("SELECT count(*) FROM ledger").fetchone()[0], 1)
        claim2 = self.accepted_return(self.submit("ORD-4000", request="second"))
        aftercare.finance(self.db, "approve", claim2["ticket_id"])
        aftercare.finance(self.db, "refund", claim2["ticket_id"])
        self.assertEqual(sum(row[0] for row in self.db.execute("SELECT CAST(amount AS REAL) FROM ledger")), 318)
        third = self.accepted_return(self.submit("ORD-4000", request="third"))
        self.assertEqual(third["status"], "payment_missing")

    def test_missing_payment_and_warehouse_dispute_replay(self):
        self.order("ORD-5000", 1, paid=None)
        claim = self.submit("ORD-5000")
        self.event(claim, "merchant", "approve")
        self.event(claim, "buyer", "ship", "SIM-5000")
        self.event(claim, "warehouse", "received")
        self.assertEqual(self.event(claim, "warehouse", "reject", "配件有争议")["status"], "inspection")
        claim = self.event(claim, "warehouse", "accept")
        self.assertEqual(claim["label"], "待核实实付")
        self.assertIsNone(claim["ticket_id"])
        returns.set_line_facts(self.db, "ORD-5000", "CUP-S", self.now - 86400, "confirmed",
                               "trusted-receipt", 31800, "acquirer-record")
        self.assertIsNotNone(self.event(claim, "finance", "recheck_payment")["ticket_id"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM ledger").fetchone()[0], 0)

    def test_exchange_stock_and_buyer_confirmation(self):
        self.order("ORD-6000", 2)
        claim = self.submit("ORD-6000", kind="exchange", target="CUP-L")
        self.assertEqual(claim["status"], "manual")
        with self.db:
            self.db.execute("UPDATE goal_products SET stock=1 WHERE sku='CUP-L'")
        self.event(claim, "merchant", "approve", "仓库实查仍有库存")
        self.event(claim, "buyer", "ship", "SIM-6000")
        self.event(claim, "warehouse", "received")
        self.event(claim, "warehouse", "accept")
        self.assertEqual(self.event(claim, "warehouse", "resend", "MOCK-NEW")["replacement_waybill"], "MOCK-NEW")
        self.event(claim, "warehouse", "resend", "MOCK-NEW")
        self.assertEqual(self.db.execute("SELECT stock FROM goal_products WHERE sku='CUP-L'").fetchone()[0], 0)
        self.assertEqual(self.event(claim, "buyer", "confirm_replacement")["status"], "closed")
        self.assertEqual(self.db.execute("SELECT count(*) FROM ledger").fetchone()[0], 0)
