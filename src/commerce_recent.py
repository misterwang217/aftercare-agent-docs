"""Add a reproducible seven-day promotion and shipment scenario to a demo copy."""

import argparse
import json
import shutil
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import date, datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from commerce_data import POLICIES
from logistics import LOCAL_TIME
from partial_returns import money


SCHEMA = """
CREATE TABLE portal_calendar(id INTEGER PRIMARY KEY CHECK(id=1), from_date TEXT NOT NULL, as_of TEXT NOT NULL);
CREATE TABLE portal_recent_orders(order_id TEXT PRIMARY KEY REFERENCES orders(id),
    arrival TEXT NOT NULL CHECK(arrival IN ('已到货','未到货')));
CREATE TABLE portal_tracking_nodes(
    order_id TEXT NOT NULL REFERENCES portal_recent_orders(order_id), ordinal INTEGER NOT NULL,
    happened_at TEXT NOT NULL, label TEXT NOT NULL, location TEXT NOT NULL,
    PRIMARY KEY(order_id,ordinal), UNIQUE(order_id,happened_at));
CREATE TABLE portal_promotions(
    id TEXT PRIMARY KEY, product_id TEXT NOT NULL REFERENCES portal_policies(product_id),
    from_date TEXT NOT NULL, through_date TEXT NOT NULL CHECK(through_date>=from_date),
    reference_cents INTEGER NOT NULL, price_cents INTEGER NOT NULL
        CHECK(price_cents>0 AND price_cents<reference_cents),
    UNIQUE(product_id,from_date));
"""
NODES = (
    (0, "payment", "已付款", "演示买家下单"),
    (2, "dispatch", "已出库", "演示商家仓"),
    (4, "pickup", "已揽收", "始发揽收网点"),
    (12, "transit", "中转运输", "区域分拨中心"),
    (19, "transit", "到达目的地网点", "目的地配送网点"),
    (27, "transit", "派送中", "派送路线"),
    (33, "delivered", "已签收", "演示收件点"),
)


def select_orders(db):
    candidates = {category: [] for category in POLICIES}
    for row in db.execute("""
        SELECT o.id,o.customer,o.title,d.product_id,p.category,d.unit_cents,l.quantity
        FROM orders o JOIN portal_orders d ON d.order_id=o.id
        JOIN portal_policies p ON p.product_id=d.product_id
        JOIN order_lines l ON l.order_id=o.id AND l.line_id=d.product_id
        WHERE NOT EXISTS(SELECT 1 FROM tickets t WHERE t.order_id=o.id)
          AND NOT EXISTS(SELECT 1 FROM portal_messages m WHERE m.order_id=o.id)
          AND NOT EXISTS(SELECT 1 FROM logistics_followups f WHERE f.order_id=o.id)
          AND NOT EXISTS(SELECT 1 FROM delivery_disputes q WHERE q.order_id=o.id)
        ORDER BY o.id DESC
    """):
        candidates[row["category"]].append(row)

    selected = {category: [] for category in candidates}
    buyers, products, extra_buyers = set(), set(), set()
    for category, rows in candidates.items():
        by_title = {}
        for row in rows:
            by_title.setdefault(row["title"], []).append(row)
        for alternatives in by_title.values():
            row = next((item for item in alternatives
                        if item["customer"] not in buyers and item["product_id"] not in products), None)
            if row is None:
                continue
            selected[category].append(row)
            buyers.add(row["customer"])
            products.add(row["product_id"])
            if len(selected[category]) == 10:
                break
        for row in rows:
            if len(selected[category]) == 10:
                break
            if row["customer"] in buyers or row["product_id"] in products:
                continue
            selected[category].append(row)
            buyers.add(row["customer"])
            products.add(row["product_id"])
    for category, rows in candidates.items():
        for row in rows:
            if row["customer"] not in buyers or row["customer"] in extra_buyers or row["product_id"] in products:
                continue
            selected[category].append(row)
            extra_buyers.add(row["customer"])
            products.add(row["product_id"])
            if len(selected[category]) == 14:
                break
    if len(buyers) != 50 or len(products) != 70 or any(len(rows) != 14 for rows in selected.values()):
        raise ValueError("可用样本不足以覆盖 50 个买家、70 个商品和五个品类")
    return selected


def update_order(db, row, start, position, category_index):
    delivered = position < 8
    if delivered:
        day, limit, hour = position % 5, 7, 8
    else:
        day, limit = ((6, 3), (5, 3), (5, 4), (4, 4), (5, 6), (4, 6))[position - 8]
        hour = 0 if day == 6 else 6
    ordered = datetime.combine(start + timedelta(days=day), time(hour), LOCAL_TIME)
    ordered += timedelta(minutes=(position * 13 + category_index * 11) % 150)
    order_id = row["id"]
    stage = NODES[limit - 1][2]
    db.execute("INSERT INTO portal_recent_orders VALUES (?,?)", (order_id, "已到货" if delivered else "未到货"))
    db.execute("UPDATE orders SET status=?, shipping=?, paid=coalesce(paid,?) WHERE id=?", (
        "已签收" if delivered else "已发货", stage, money(row["unit_cents"] * row["quantity"]), order_id))
    db.execute("UPDATE order_details SET ordered_on=? WHERE order_id=?", (ordered.date().isoformat(), order_id))
    db.execute("UPDATE portal_orders SET ordered_at=? WHERE order_id=?", (ordered.isoformat(), order_id))
    db.execute("DELETE FROM logistics_events WHERE order_id=?", (order_id,))
    for ordinal, (hours, kind, label, location) in enumerate(NODES[:limit], 1):
        happened = ordered + timedelta(hours=hours)
        db.execute("INSERT INTO portal_tracking_nodes VALUES (?,?,?,?,?)",
                   (order_id, ordinal, happened.isoformat(), label, location))
        db.execute("INSERT INTO logistics_events VALUES (?,?,?,?,?)",
                   (order_id, f"R{ordinal}", int(happened.timestamp()), kind, ""))


def add_promotions(db, start, as_of, recent_products):
    # Use the lowest observed simulated catalog price as the fixed comparison price for each SKU.
    prices = db.execute("""
        SELECT product_id,min(unit_cents) AS price FROM portal_orders
        GROUP BY product_id ORDER BY product_id
    """).fetchall()
    entries = []
    for index, (product, price) in enumerate(prices):
        for number, offset in enumerate((640, 410, 160)[:1 + index % 3], 1):
            first = start - timedelta(days=offset - index % 27)
            last = first + timedelta(days=3 + index % 8)
            percent = 5 + (index + number * 3) % 17
            entries.append((f"{product}-{number}", product, first.isoformat(), last.isoformat(),
                            price, price * (100 - percent) // 100))
        if product in recent_products:
            first = start + timedelta(days=index % 5)
            last = as_of + timedelta(days=1 + index % 5)
            percent = 8 + index % 15
            entries.append((f"{product}-R", product, first.isoformat(), last.isoformat(),
                            price, price * (100 - percent) // 100))
    db.executemany("INSERT INTO portal_promotions VALUES (?,?,?,?,?,?)", entries)


def summary(db, start, as_of):
    totals = dict(db.execute("SELECT arrival,count(*) FROM portal_recent_orders GROUP BY arrival"))
    buyers, products, names = db.execute("""
        SELECT count(DISTINCT o.customer),count(DISTINCT d.product_id),count(DISTINCT o.title)
        FROM portal_recent_orders r JOIN orders o ON o.id=r.order_id JOIN portal_orders d ON d.order_id=o.id
    """).fetchone()
    promo_products, promo_periods = db.execute("SELECT count(DISTINCT product_id),count(*) FROM portal_promotions").fetchone()
    recent_products = db.execute("""
        SELECT count(DISTINCT product_id) FROM portal_promotions WHERE from_date<=? AND through_date>=?
    """, (as_of.isoformat(), start.isoformat())).fetchone()[0]
    categories = dict(db.execute("""
        SELECT p.category,count(*) FROM portal_recent_orders r JOIN portal_orders o USING(order_id)
        JOIN portal_policies p ON p.product_id=o.product_id GROUP BY p.category
    """))
    return {"from_date": start.isoformat(), "as_of": as_of.isoformat(),
            "buyers": buyers, "sample_products": products, "sample_product_names": names, "orders_by_arrival": totals,
            "orders_by_category": categories, "all_promotion_products": promo_products, "promotion_periods": promo_periods,
            "recent_promotion_products": recent_products,
            "tracking_nodes": db.execute("SELECT count(*) FROM portal_tracking_nodes").fetchone()[0]}


def build(source, output, as_of):
    if output.exists():
        raise FileExistsError("请指定新的演示目录")
    start = as_of - timedelta(days=6)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".commerce-recent-", dir=output.parent) as temporary:
        stage = Path(temporary) / "portal"
        stage.mkdir()
        with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as original:
            with closing(sqlite3.connect(stage / "commerce.sqlite")) as db:
                original.backup(db)
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA foreign_keys=ON")
                selection = select_orders(db)
                db.executescript(SCHEMA)
                with db:
                    db.execute("INSERT INTO portal_calendar VALUES (1,?,?)", (start.isoformat(), as_of.isoformat()))
                    recent_products = set()
                    for rows in selection.values():
                        first = rows[0]
                        second = next(row for row in rows[8:] if row["title"] != first["title"])
                        recent_products.update((first["product_id"], second["product_id"]))
                    for category_index, rows in enumerate(selection.values()):
                        for position, row in enumerate(rows):
                            update_order(db, row, start, position, category_index)
                    add_promotions(db, start, as_of, recent_products)
                report = summary(db, start, as_of)
                if (db.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
                        or db.execute("PRAGMA foreign_key_check").fetchone()
                        or report["orders_by_arrival"] != Counter({"已到货": 40, "未到货": 30})
                        or report["recent_promotion_products"] != 10):
                    raise ValueError("最近七天的样本库未通过校验")
        shutil.copyfile(source.with_name("accounts.json"), stage / "accounts.json")
        (stage / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        stage.rename(output)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--as-of", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    report = build(args.source, args.output, args.as_of)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
