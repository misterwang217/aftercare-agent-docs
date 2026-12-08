"""Coupon campaigns for the simulated store."""

from datetime import date, timedelta

from partial_returns import money


SCHEMA = """
CREATE TABLE portal_coupon_campaigns(
    product_id TEXT NOT NULL REFERENCES portal_policies(product_id),
    code TEXT NOT NULL UNIQUE,
    from_date TEXT NOT NULL,
    through_date TEXT NOT NULL CHECK(through_date >= from_date),
    min_cents INTEGER NOT NULL CHECK(min_cents > 0),
    amount_cents INTEGER NOT NULL CHECK(amount_cents > 0 AND amount_cents <= min_cents),
    PRIMARY KEY(product_id, from_date)
)
"""
# SKU and title identify the exact variant in the 998-product demo.
CAMPAIGNS = (
    ("SKU-002", "三只松鼠 每日坚果", "NUTS5", -3, 2, 5900, 500),
    ("SKU-098", "三只松鼠 每日坚果", "NUTS8", -12, -1, 6900, 800),
    ("SKU-168", "华为 Mate 60 Pro", "PHONE50", -1, 3, 299900, 5000),
    ("SKU-409", "全棉时代 纱布浴巾", "TOWEL10", -2, 4, 9900, 1000),
    ("SKU-612", "Nike 运动T恤", "TEE15", -3, 1, 12900, 1500),
    ("SKU-365", "Lancôme 小黑瓶精华", "BEAUTY30", -1, 5, 49900, 3000),
    ("SKU-110", "蒙牛 安慕希酸奶", "DAIRY6", 1, 6, 4900, 600),
)


def seed_coupon_campaigns(db):
    with db:
        db.execute("BEGIN IMMEDIATE")
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        if "portal_coupon_campaigns" in tables or "portal_calendar" not in tables:
            return
        snapshot = db.execute("SELECT as_of FROM portal_calendar WHERE id=1").fetchone()
        if not snapshot:
            return
        as_of = date.fromisoformat(snapshot[0])
        db.execute(SCHEMA)
        for sku, title, code, start, end, minimum, amount in CAMPAIGNS:
            db.execute("""INSERT INTO portal_coupon_campaigns
                          SELECT product_id,?,?,?,?,? FROM portal_policies WHERE product_id=? AND title=?""",
                       (code, (as_of + timedelta(days=start)).isoformat(), (as_of + timedelta(days=end)).isoformat(),
                        minimum, amount, sku, title))


def coupon_offer(db, product, as_of):
    coupon = None
    if as_of and db.execute("SELECT 1 FROM sqlite_schema WHERE name='portal_coupon_campaigns' AND type='table'").fetchone():
        coupon = db.execute("""SELECT code,through_date,min_cents,amount_cents
                               FROM portal_coupon_campaigns WHERE product_id=? AND ? BETWEEN from_date AND through_date
                               ORDER BY amount_cents DESC,through_date LIMIT 1""",
                            (product["product_id"], as_of)).fetchone()
    label = f"{product['title']}（{product['product_id']}）"
    if not coupon:
        return f"我查了一下，{label}目前没有可用优惠券。"
    return (f"{label}有一张可用的演示优惠券 {coupon['code']}，商品满 ¥{money(coupon['min_cents'])} 减 "
            f"¥{money(coupon['amount_cents'])}，有效至 {coupon['through_date']}。这张券用于新订单。")
