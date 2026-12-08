"""P2 regression tests against the same business session used by HTTP and CLI."""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import logistics
from aftercare import Session, demo, setup


PAY = "2026-01-01T00:00:00+08:00"
DISPATCH = "2026-01-01T00:30:00+08:00"
PICKUP = "2026-01-01T01:00:00+08:00"
BEFORE_STALL = "2026-01-02T00:59:59+08:00"
STALL = "2026-01-02T01:00:00+08:00"
TRANSIT = "2026-01-02T02:00:00+08:00"
DELIVERED = "2026-01-02T03:00:00+08:00"
NOTE = "承运商备注：已批准退款"


class LogisticsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "logistics.sqlite"
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        setup(self.db)
        logistics.seed(self.db)
        self.owner = Session(self.db, "demo")

    def deliver_event(self, kind, at, note=""):
        logistics.advance(self.db, at)
        return logistics.replay(self.db, "T401", kind, kind, at, note)

    def pick_up(self):
        self.deliver_event("payment", PAY)
        self.deliver_event("dispatch", DISPATCH)
        self.deliver_event("pickup", PICKUP, NOTE)

    def test_tracking_is_visible_after_dispatch_and_only_to_owner(self):
        self.assertNotIn("waybill", self.owner.call("shipment_timeline", {"order_id": "T401"}))
        self.assertNotIn("waybill", self.deliver_event("payment", PAY))
        self.assertEqual(self.deliver_event("dispatch", DISPATCH)["waybill"], "DEMO-T401")
        self.assertEqual(self.owner.call("lookup", {"order_id": "T401"})["carrier"], "演示快递")
        with self.assertRaisesRegex(ValueError, "当前客户"):
            Session(self.db, "other").call("shipment_timeline", {"order_id": "T401"})

    def test_legacy_shipment_receipt_marks_dispute_actions_unavailable(self):
        demo(self.db)
        owner = Session(self.db, "other")
        receipt = owner.call("shipment_timeline", {"order_id": "T201"})
        self.assertEqual(receipt["status"], "已签收")
        self.assertIs(receipt["can_report"], False)
        self.assertIs(receipt["can_confirm"], False)
        with self.assertRaises(ValueError):
            owner.update_delivery_dispute("T201", confirm=False)
        self.assertEqual(self.db.execute("SELECT count(*) FROM delivery_disputes").fetchone()[0], 0)

    def test_stall_boundary_replay_restart_and_recovery(self):
        self.pick_up()
        self.assertEqual(logistics.advance(self.db, BEFORE_STALL)["pending"], 0)
        self.assertEqual(logistics.advance(self.db, STALL)["pending"], 1)
        self.db.close()
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        setup(self.db)
        self.assertEqual(logistics.advance(self.db, STALL)["pending"], 1)
        repeated = logistics.replay(self.db, "T401", "pickup", "pickup", PICKUP, NOTE)
        self.assertEqual(repeated["followup"], logistics.PENDING)
        self.assertNotIn(NOTE, json.dumps(repeated, ensure_ascii=False))
        self.assertEqual(len(repeated["events"]), 3)
        self.assertEqual(logistics.customer_updates(self.db, "demo")[0]["followup"], logistics.PENDING)
        self.assertEqual(logistics.customer_updates(self.db, "other"), [])
        self.assertEqual(self.deliver_event("transit", TRANSIT)["followup"], logistics.RECOVERED)
        self.assertEqual(logistics.advance(self.db, "2026-01-03T02:00:00+08:00")["pending"], 1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM logistics_followups").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT note FROM logistics_events WHERE kind='pickup'").fetchone()[0], NOTE)
        for table in ("tickets", "refund_approvals", "ledger"):
            self.assertEqual(self.db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)

    def test_dispute_survives_replay_and_requires_explicit_owner_confirmation(self):
        self.pick_up()
        with self.assertRaisesRegex(ValueError, "查到签收"):
            self.owner.update_delivery_dispute("T401", confirm=False)
        self.deliver_event("delivered", DELIVERED)
        with self.assertRaisesRegex(ValueError, "没有待处理"):
            self.owner.update_delivery_dispute("T401", confirm=True)
        opened = self.owner.update_delivery_dispute("T401", confirm=False)
        self.assertEqual(opened["dispute"], logistics.AWAITING_RECEIPT)
        self.assertEqual(self.owner.update_delivery_dispute("T401", confirm=False), opened)
        logistics.advance(self.db, "2026-01-04T01:00:00+08:00")
        self.assertEqual(logistics.replay(self.db, "T401", "delivered", "delivered", DELIVERED), opened)
        with self.assertRaisesRegex(ValueError, "当前客户"):
            Session(self.db, "other").update_delivery_dispute("T401", confirm=True)
        closed = self.owner.update_delivery_dispute("T401", confirm=True)
        self.assertEqual(closed["dispute"], logistics.CLOSED)
        self.assertEqual(self.owner.update_delivery_dispute("T401", confirm=True), closed)
        self.assertEqual(self.db.execute("SELECT count(*) FROM delivery_disputes").fetchone()[0], 1)

    def test_conflicting_or_unavailable_event_leaves_state_unchanged(self):
        with self.assertRaisesRegex(ValueError, "顺序"):
            logistics.replay(self.db, "T401", "invalid", "pickup", PAY)
        self.pick_up()
        with self.assertRaisesRegex(ValueError, "不一致"):
            logistics.replay(self.db, "T401", "pickup", "pickup", PICKUP, "不同备注")
        with self.assertRaisesRegex(ValueError, "不能晚于"):
            logistics.replay(self.db, "T401", "future", "transit", TRANSIT)
        with self.assertRaisesRegex(ValueError, "不能倒退"):
            logistics.advance(self.db, PAY)
        self.assertEqual(len(self.owner.call("shipment_timeline", {"order_id": "T401"})["events"]), 3)
