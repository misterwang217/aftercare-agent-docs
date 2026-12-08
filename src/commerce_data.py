"""Build an isolated local commerce and after-sales demonstration database."""

import argparse
import hashlib
import heapq
import json
import secrets
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from tempfile import TemporaryDirectory

from aftercare import setup
from logistics import LOCAL_TIME


PASSWORD_ROUNDS = 600_000
WINDOWS = (
    ("2024-01-01", "2024-02-01", "2025-01-03"),
    ("2024-04-01", "2024-05-01", "2025-05-04"),
    ("2024-07-01", "2024-08-01", "2025-09-05"),
    ("2024-10-01", "2024-11-01", "2026-01-06"),
    ("2024-12-01", "2025-01-01", "2026-06-07"),
    ("2025-01-01", "2025-02-01", "2026-11-29"),
)
POLICIES = {
    "食品生鲜": ("变质、破损或少件时，保留外包装并提交照片，由售后核实。",
                 "品质问题经核实后可协商补发；提交订单凭证和到货照片。", 2),
    "3C电子": ("保留设备、配件和包装，提供故障描述；售后核验设备后处理。",
               "功能异常或型号发错时，提供型号与故障现象，由售后核验。", 7),
    "美妆护肤": ("核对封签、批次和包装。破损或发错时提供照片与订单凭证。",
                  "核验商品批次与包装状态，型号发错可申请更换。", 7),
    "家居日用": ("保留商品、配件和包装；破损或缺件时注明位置并提交照片。",
                  "规格发错或部件缺失时，提交规格标识并由售后核验。", 7),
    "服装鞋帽": ("保留吊牌、配件和包装；提交实际尺码与订单规格供核对。",
                  "尺码或颜色需要变更时，注明目标规格，售后核验库存。", 7),
}
CARRIERS = (("申通", "ST"), ("圆通", "YT"), ("顺丰", "SF"))
STATUSES = {
    "Delivered": ("已签收", "已签收", ("payment", "dispatch", "pickup", "transit", "delivered")),
    "Shipped": ("已发货", "运输中", ("payment", "dispatch", "pickup", "transit")),
    "Paid": ("已付款", None, ("payment",)),
    "Pending": ("待付款", None, ()),
    "Cancelled": ("已取消", None, ()),
}
SCHEMA = """
CREATE TABLE portal_profiles(
    customer TEXT PRIMARY KEY, display_name TEXT NOT NULL, age INTEGER NOT NULL,
    address TEXT NOT NULL, registered_on TEXT NOT NULL);
CREATE TABLE portal_accounts(
    username TEXT PRIMARY KEY, role TEXT NOT NULL CHECK(role IN ('buyer','staff')),
    customer TEXT REFERENCES portal_profiles(customer), salt BLOB NOT NULL, password_hash BLOB NOT NULL,
    CHECK ((role='buyer' AND customer IS NOT NULL) OR (role='staff' AND customer IS NULL)));
CREATE TABLE portal_policies(
    product_id TEXT PRIMARY KEY, title TEXT NOT NULL, category TEXT NOT NULL,
    return_terms TEXT NOT NULL, exchange_terms TEXT NOT NULL, days INTEGER NOT NULL,
    coupon_code TEXT NOT NULL, coupon_min_cents INTEGER NOT NULL, coupon_cents INTEGER NOT NULL);
CREATE TABLE portal_orders(
    order_id TEXT PRIMARY KEY REFERENCES orders(id), product_id TEXT NOT NULL REFERENCES portal_policies(product_id),
    ordered_at TEXT NOT NULL, unit_cents INTEGER NOT NULL, waybill TEXT NOT NULL UNIQUE);
CREATE TABLE portal_messages(
    id INTEGER PRIMARY KEY, customer TEXT NOT NULL REFERENCES portal_profiles(customer),
    order_id TEXT REFERENCES orders(id), role TEXT NOT NULL CHECK(role IN ('buyer','agent')),
    message TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX portal_messages_customer ON portal_messages(customer, id);
"""


def password_digest(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PASSWORD_ROUNDS)


def source_sample(db, orders_per_category):
    for start, end, target in WINDOWS:
        for category in POLICIES:
            rows = db.execute("""
                SELECT order_id, user_id, product_id, product_name, brand, category, quantity, price, order_status, order_time
                FROM purchased_orders WHERE order_time >= ? AND order_time < ? AND category=?
                  AND CAST(price AS REAL) > 0
                ORDER BY order_time, order_id LIMIT ?
            """, (start, end, category, orders_per_category)).fetchall()
            if len(rows) != orders_per_category:
                raise ValueError(f"{start} 的 {category} 订单不足以制作演示样本")
            shift = date.fromisoformat(target) - date.fromisoformat(start)
            for row in rows:
                ordered = datetime.fromisoformat(row["order_time"]) + shift
                yield row, ordered.replace(tzinfo=LOCAL_TIME)


def add_account(db, username, role, customer=None):
    password = secrets.token_urlsafe(12)
    salt = secrets.token_bytes(16)
    db.execute("INSERT INTO portal_accounts VALUES (?,?,?,?,?)",
               (username, role, customer, salt, password_digest(password, salt)))
    return {"id": username, "password": password}


def store_product_specs(db, items):
    db.execute("""
        CREATE TABLE portal_product_specs(
            product_id TEXT PRIMARY KEY REFERENCES portal_policies(product_id),
            kind TEXT NOT NULL, attributes TEXT NOT NULL)
    """)
    db.executemany("INSERT INTO portal_product_specs VALUES (?,?,?)", (
        (item["sku"], item["kind"], json.dumps(item["attributes"], ensure_ascii=False)) for item in items
    ))


def insert_sample(db, sample, source_buyers, products):
    statuses = {}
    for index, (row, ordered) in enumerate(sample, 1):
        owner = source_buyers[row["user_id"]]
        product = products.setdefault(row["product_id"], f"SKU-{len(products) + 1:03}")
        order = f"ORD-{index:04}"
        title, category = row["product_name"], row["category"]
        return_terms, exchange_terms, days = POLICIES[category]
        coupon = list(POLICIES).index(category) + 1
        try:
            cents = int((Decimal(row["price"]) * 100).quantize(Decimal("1")))
        except (InvalidOperation, ValueError):
            raise ValueError("演示样本的商品单价格式无效") from None
        if cents <= 0:
            raise ValueError("演示商品单价须大于零")
        status, shipping, events = STATUSES[row["order_status"]]
        statuses[status] = statuses.get(status, 0) + 1
        carrier, prefix = CARRIERS[((index - 1) + (index - 1) // 6) % len(CARRIERS)]
        waybill = f"SIM-{prefix}-{index:08}"
        quantity = row["quantity"]
        demo_paid = f"{Decimal(cents * quantity) / 100:.2f}" if status not in ("待付款", "已取消") else None

        db.execute("INSERT OR IGNORE INTO portal_policies VALUES (?,?,?,?,?,?,?,?,?)",
                   (product, title, category, return_terms, exchange_terms, days, f"DEMO-{coupon:02}", 5900, 500))
        db.execute("INSERT INTO orders VALUES (?,?,?,?,?,?,?)",
                   (order, owner, title, status, shipping, carrier, demo_paid))
        db.execute("INSERT INTO order_details VALUES (?,?)", (order, ordered.date().isoformat()))
        # Even the synthetic figures are for staff review, with no refundable line allocation.
        db.execute("INSERT INTO order_lines VALUES (?,?,?,?,?,?,?,?,?)",
                   (order, product, title, row["brand"], category, quantity, None, "CNY", 1))
        db.execute("INSERT INTO portal_orders VALUES (?,?,?,?,?)",
                   (order, product, ordered.isoformat(), cents, waybill))
        db.execute("INSERT INTO logistics_shipments VALUES (?,?,?)", (order, carrier, waybill))
        for step, kind in enumerate(events):
            at = int((ordered + timedelta(hours=step * 10)).timestamp())
            db.execute("INSERT INTO logistics_events VALUES (?,?,?,?,?)", (order, kind, at, kind, ""))
    return statuses


def build(source, output, orders_per_category=2, buyer_count=6):
    if orders_per_category < 1 or buyer_count < 1:
        raise ValueError("每组订单和虚拟买家数均须为正整数")
    source_uri = source.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(source_uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        sample = list(source_sample(db, orders_per_category))
    build_dataset(sample, output, buyer_count)


def build_dataset(sample, output, buyer_count, catalogue=None):
    if output.exists():
        raise FileExistsError("请指定新的演示目录")
    if not sample or buyer_count < 1:
        raise ValueError("订单样本及虚拟买家数均须大于零")
    if len({row["order_id"] for row, _ in sample}) != len(sample):
        raise ValueError("抽样中出现重复的来源订单")

    originals = Counter(row["user_id"] for row, _ in sample)
    if buyer_count > len(originals):
        raise ValueError("来源客户不足以为每个虚拟买家分配订单")
    buyer_load = [(0, index) for index in range(1, buyer_count + 1)]
    source_buyers = {}
    for original, size in originals.most_common():
        count, index = heapq.heappop(buyer_load)
        source_buyers[original] = f"BUY-{index:03}"
        heapq.heappush(buyer_load, (count + size, index))
    earliest_by_buyer = {}
    for row, ordered in sample:
        buyer = source_buyers[row["user_id"]]
        earliest_by_buyer[buyer] = min(earliest_by_buyer.get(buyer, ordered.date()), ordered.date())
    products = {origin: item["sku"] for origin, item in (catalogue or {}).items()}
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".commerce-", dir=output.parent) as temporary:
        stage = Path(temporary) / "portal"
        stage.mkdir()
        with closing(sqlite3.connect(stage / "commerce.sqlite")) as db:
            db.execute("PRAGMA foreign_keys=ON")
            setup(db)
            db.executescript(SCHEMA)
            with db:
                accounts = []
                for index, (customer, earliest) in enumerate(sorted(earliest_by_buyer.items()), 1):
                    register = max(date(2025, 1, 1), earliest - timedelta(days=5))
                    db.execute("INSERT INTO portal_profiles VALUES (?,?,?,?,?)", (
                        customer, f"演示买家{index:02}", 22 + 4 * ((index - 1) % 11),
                        f"样例市青禾区演示路 {index} 号（虚构地址）", register.isoformat()))
                    accounts.append(add_account(db, customer, "buyer", customer))
                staff = add_account(db, "staff01", "staff")
                statuses = insert_sample(db, sample, source_buyers, products)
                if catalogue:
                    store_product_specs(db, catalogue.values())
            if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or db.execute("PRAGMA foreign_key_check").fetchone():
                raise ValueError("演示数据库完整性校验失败")
        (stage / "accounts.json").write_text(json.dumps({"staff": staff, "buyers": accounts}, ensure_ascii=False, indent=2),
                                             encoding="utf-8")
        (stage / "summary.json").write_text(json.dumps({
            "orders": len(sample), "source_buyers_sampled": len(originals), "demo_buyers": len(accounts),
            "product_policies": len(products), "statuses": statuses,
            "products_with_simulated_specs": len(catalogue or {}),
            "orders_per_buyer": dict(sorted(Counter(count for count, _ in buyer_load).items())),
            "order_date_min": str(min(ordered.date() for _, ordered in sample)),
            "order_date_max": str(max(ordered.date() for _, ordered in sample)),
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        stage.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--orders-per-category", type=int, default=2, help="每个品类在每个时间段的抽样数量")
    parser.add_argument("--buyers", type=int, default=6, help="虚拟买家数量")
    args = parser.parse_args()
    build(args.source, args.output, args.orders_per_category, args.buyers)
    print((args.output / "summary.json").read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
