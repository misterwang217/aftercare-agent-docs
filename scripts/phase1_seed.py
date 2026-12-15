"""Create a new local master only from the script-generated demo."""
from pathlib import Path
import sqlite3
import sys
from contextlib import closing
import hashlib

ROOT = Path(__file__).resolve().parents[1]



sys.path.insert(0, str(ROOT / "src"))
from commerce_recent import SCHEMA as recent
from commerce_coupons import SCHEMA as coupons


def freeze(source, target):
    if target.exists():
        raise FileExistsError(target)
    with closing(sqlite3.connect(source.resolve().as_uri()+"?mode=ro", uri=True)) as src, \
            closing(sqlite3.connect(target)) as db:
        src.backup(db)
        db.executescript(recent + coupons)
        with db:
            db.execute("INSERT INTO portal_calendar VALUES (1,'2026-12-01','2026-12-07')")
            db.execute("INSERT INTO portal_promotions VALUES ('promo','SKU-001','2026-12-06','2026-12-09',159900,149900)")
            db.execute("INSERT INTO portal_coupon_campaigns VALUES ('SKU-001','PHONE5','2026-12-06','2026-12-09',99900,500)")
        with db:
            db.execute("UPDATE order_lines SET quantity=2 WHERE order_id='ORD-9807'")
            db.execute("UPDATE orders SET paid='318.00' WHERE id='ORD-9807'")
            db.execute("UPDATE return_line_facts SET payment_cents=31800 WHERE order_id='ORD-9807'")
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        assert not db.execute("SELECT customer FROM orders EXCEPT SELECT customer FROM goal_buyers").fetchall()
        assert db.execute("SELECT count(*) FROM orders").fetchone()[0] == 16
        assert db.execute("SELECT preference FROM goal_preferences ORDER BY customer").fetchall() == [('light',), ('large',)]
    target.chmod(0o444)
    print(hashlib.sha256(target.read_bytes()).hexdigest())


if __name__ == "__main__":
    base = ROOT / ".local/phase1"
    freeze(base / "seed-001/commerce.sqlite", base / "core-v2.sqlite")
