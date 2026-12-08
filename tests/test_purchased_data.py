import csv
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from aftercare import Session, finance
from partial_returns import MANUAL
from purchased_data import ORDER_COLUMNS, USER_COLUMNS, import_database


def write_csv(path, encoding, columns, rows):
    with path.open("w", encoding=encoding, newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


class PurchasedImportTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.source = Path(directory.name)
        self.database = self.source / "result.sqlite"
        write_csv(self.source / "user.csv", "gb18030", USER_COLUMNS, [
            {"user_id": "U1", "user_name": "示例客户"},
            {"user_id": "U2"},
        ])

    def write_order(self, user):
        write_csv(self.source / "order.csv", "utf-8-sig", ORDER_COLUMNS, [{
            "order_id": "O1", "user_id": user, "product_id": "P1", "order_time": "2025-01-02 13:45:00",
            "quantity": "2", "amount": "150.00", "price": "75.00", "order_status": "Delivered",
            "product_name": "演示背包", "brand": "示例牌", "category": "背包",
        }])

    def test_import_connects_to_customer_search_and_keeps_unverified_amount_out_of_refunds(self):
        self.write_order("U1")
        self.assertEqual(import_database(self.source, self.database), (2, 1))
        with closing(sqlite3.connect(self.database)) as db:
            db.row_factory = sqlite3.Row
            self.assertEqual(db.execute("SELECT user_name FROM users WHERE user_id='U1'").fetchone()[0], "示例客户")
            self.assertEqual(db.execute("SELECT amount FROM purchased_orders").fetchone()[0], "150.00")
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())

            owner = Session(db, "U1")
            search = owner.call("search_orders", {
                "start_date": "2025-01-02", "end_date": "2025-01-02", "brand": "示例牌",
                "category": "背包", "quantity": 2,
            })
            self.assertEqual([(row["id"], row["line_id"]) for row in search], [("O1", "P1")])
            order = owner.call("lookup", {"order_id": "O1"})
            self.assertEqual((order["status"], order["paid"], order["shipping"]), ("Delivered", None, None))
            self.assertNotIn("user_name", order)
            with self.assertRaisesRegex(ValueError, "没有这笔"):
                Session(db, "U2").call("lookup", {"order_id": "O1"})

            quote = owner.call("draft_partial_return", {
                "order_id": "O1", "line_id": "P1", "quantity": 1, "reason": "需要人工核验",
            })
            self.assertTrue(quote["review_required"])
            self.assertIsNone(quote["amount_cents"])
            ticket = owner.confirm(owner.pending.id)
            self.assertEqual(ticket["status"], MANUAL)
            with self.assertRaisesRegex(ValueError, "须人工核实"):
                finance(db, "approve", ticket["id"])
            self.assertEqual(db.execute("SELECT count(*) FROM ledger").fetchone()[0], 0)

        before = self.database.read_bytes()
        with self.assertRaises(FileExistsError):
            import_database(self.source, self.database)
        self.assertEqual(self.database.read_bytes(), before)

    def test_order_for_unknown_user_does_not_publish_a_partial_database(self):
        self.write_order("unknown")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "FOREIGN KEY"):
            import_database(self.source, self.database)
        self.assertFalse(self.database.exists())
