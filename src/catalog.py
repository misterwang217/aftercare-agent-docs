"""Verified-field catalog and read-only summaries for the synthetic P3 demo."""

from partial_returns import begin_write


SCHEMA = """
CREATE TABLE IF NOT EXISTS catalog_products(
    id TEXT PRIMARY KEY, name TEXT NOT NULL, capacity_l INTEGER, weight_g INTEGER,
    price_cents INTEGER NOT NULL, policy TEXT, source TEXT NOT NULL, policy_source TEXT);
CREATE TABLE IF NOT EXISTS demo_shops(id TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS demo_shop_orders(order_id TEXT PRIMARY KEY, shop_id TEXT NOT NULL);
"""

SHOPS = {"shop-a": "青禾演示店", "shop-b": "远山演示店"}
PRODUCTS = (
    ("P501", "青禾通勤包", 16, 620, 12900, "签收后 7 日内可申请退货，须经人工核验。",
     "虚构商品规格表 P501 v1", "虚构店铺规则 QH-R1"),
    ("P502", "远山轻行包", 22, None, 23900, None, "虚构商品规格表 P502 v1", None),
)
ORDERS = (
    ("T501", "demo", "青禾通勤包", "129.00", "shop-a"),
    ("T502", "other", "青禾双肩小包", "150.00", "shop-a"),
    ("T503", "demo", "远山轻行包", "239.00", "shop-b"),
)


def seed(db):
    with db:
        begin_write(db)
        db.executemany("INSERT OR IGNORE INTO demo_shops VALUES (?,?)", SHOPS.items())
        db.executemany("INSERT OR IGNORE INTO catalog_products VALUES (?,?,?,?,?,?,?,?)", PRODUCTS)
        for order_id, customer, title, paid, shop_id in ORDERS:
            if db.execute("SELECT 1 FROM demo_shop_orders WHERE order_id=? AND shop_id=?", (order_id, shop_id)).fetchone():
                continue
            if db.execute("SELECT 1 FROM orders WHERE id=?", (order_id,)).fetchone():
                raise ValueError(f"演示单号 {order_id} 已存在，无法确认店铺归属")
            db.execute("INSERT INTO orders VALUES (?,?,?,?,?,?,?)",
                       (order_id, customer, title, "已发货", "已签收", "示例快递", paid))
            db.execute("INSERT INTO demo_shop_orders VALUES (?,?)", (order_id, shop_id))
            if order_id == "T502":
                db.execute("INSERT INTO order_lines VALUES (?,?,?,?,?,?,?,?,?)",
                           (order_id, "L1", title, "青禾", "背包", 2, 15000, "CNY", 1))


def list_products(db):
    return [dict(row) for row in db.execute("SELECT id,name FROM catalog_products WHERE trim(source)<>'' ORDER BY id")]


def compare(db, first, second):
    if first == second:
        raise ValueError("请选择两款不同的商品")
    products = {row["id"]: row for row in db.execute("""
        SELECT id,name,capacity_l,weight_g,price_cents,policy,source,policy_source
        FROM catalog_products WHERE id IN (?,?) AND trim(source)<>''
        """, (first, second))}
    if len(products) != 2:
        raise ValueError("目录中找不到所选商品，请重新选择")
    result = []
    for product_id in (first, second):
        row = products[product_id]
        item = {key: row[key] for key in ("id", "name", "capacity_l", "weight_g", "price_cents", "source")}
        if row["policy"] and row["policy_source"] and row["policy_source"].strip():
            item.update(policy=row["policy"], policy_source=row["policy_source"])
        result.append(item)
    return {"currency": "CNY", "products": result}


def merchant_summary(db, shop_id, payable_amount):
    shop = db.execute("SELECT name FROM demo_shops WHERE id=?", (shop_id,)).fetchone()
    if not shop:
        raise ValueError("该会话没有可查询的演示店铺")
    rows = db.execute("""
        WITH own_orders AS (
            SELECT o.id, o.paid FROM demo_shop_orders m JOIN orders o ON o.id=m.order_id WHERE m.shop_id=?
        )
        SELECT 'paid' AS kind, paid AS amount FROM own_orders
        UNION ALL
        SELECT 'refund', l.amount FROM own_orders o JOIN tickets t ON t.order_id=o.id JOIN ledger l ON l.ticket=t.id
        """, (shop_id,))
    totals = {"paid": 0, "refund": 0}
    counts = totals.copy()
    for row in rows:
        kind = row["kind"]
        counts[kind] += 1
        totals[kind] += int(payable_amount(row["amount"]).replace(".", ""))
    return {"shop": shop["name"], "currency": "CNY", "order_count": counts["paid"],
            "paid_cents": totals["paid"], "refund_count": counts["refund"], "refunded_cents": totals["refund"]}
