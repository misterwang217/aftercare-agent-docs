"""Import the purchased CSV snapshots into a new local aftercare database."""

import argparse
import csv
import os
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from aftercare import setup


USER_COLUMNS = (
    "user_id", "user_name", "gender", "age", "register_time", "register_channel",
    "user_region_id", "user_province_name", "user_region_level", "user_province_population",
    "user_province_gdp", "total_purchase_times", "total_purchase_amount", "last_purchase_time",
    "click_count", "cart_count",
)
ORDER_COLUMNS = (
    "order_id", "user_id", "product_id", "order_time", "quantity", "amount", "payment_method",
    "promotion_type", "order_status", "shipping_city", "fulfillment_time", "gender", "age",
    "user_province_name", "product_name", "brand", "category", "price", "is_hot", "launch_date",
    "product_region_id", "product_province_name", "product_region_level", "description",
)


def source_rows(path, encoding, columns):
    with path.open(encoding=encoding, newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        header = reader.fieldnames or []
        if len(header) != len(columns) or set(header) != set(columns):
            raise ValueError(f"{path.name} 的表头与购入数据格式不一致")
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"{path.name} 第 {reader.line_num} 行列数不符")
            yield reader.line_num, row


def user_records(path):
    for _, row in source_rows(path, "gb18030", USER_COLUMNS):
        yield tuple(row[column] for column in USER_COLUMNS)


def order_records(path):
    for line, row in source_rows(path, "utf-8-sig", ORDER_COLUMNS):
        try:
            quantity = int(row["quantity"])
            order_time = row["order_time"].strip()
            day = datetime.fromisoformat(order_time).date().isoformat()
            if quantity <= 0 or order_time[:10] != day:
                raise ValueError
        except ValueError:
            raise ValueError(f"{path.name} 第 {line} 行的数量或下单时间无效") from None
        row["quantity"] = quantity
        yield tuple(row[column] for column in ORDER_COLUMNS)


def load_source(db, table, columns, types, records):
    # Table and column names come from the formats above. CSV values are parameters.
    definitions = ", ".join(f"{column} {types.get(column, 'TEXT NOT NULL')}" for column in columns)
    db.execute(f"CREATE TABLE {table} ({definitions})")
    parameters = ", ".join("?" for _ in columns)
    return db.executemany(f"INSERT INTO {table} VALUES ({parameters})", records).rowcount


def populate(db, source):
    db.execute("PRAGMA foreign_keys = ON")
    setup(db)
    with db:
        users = load_source(db, "users", USER_COLUMNS, {
            "user_id": "TEXT NOT NULL PRIMARY KEY CHECK (user_id <> '' AND user_id = trim(user_id))",
        }, user_records(source / "user.csv"))
        orders = load_source(db, "purchased_orders", ORDER_COLUMNS, {
            "order_id": "TEXT NOT NULL PRIMARY KEY CHECK (order_id <> '' AND order_id = trim(order_id))",
            "user_id": "TEXT NOT NULL REFERENCES users(user_id)",
            "product_id": "TEXT NOT NULL CHECK (product_id <> '' AND product_id = trim(product_id))",
            "quantity": "INTEGER NOT NULL CHECK (quantity > 0)",
        }, order_records(source / "order.csv"))
        if not users or not orders:
            raise ValueError("用户表或订单表为空")
        db.execute("""
            INSERT INTO orders (id, customer, title, status)
            SELECT order_id, user_id, product_name, nullif(order_status, '')
            FROM purchased_orders
        """)
        db.execute("""
            INSERT INTO order_details (order_id, ordered_on)
            SELECT order_id, substr(trim(order_time), 1, 10)
            FROM purchased_orders
        """)
        db.execute("""
            INSERT INTO order_lines (order_id, line_id, title, brand, category, quantity, currency)
            SELECT order_id, product_id, product_name, brand, category, quantity, ''
            FROM purchased_orders
        """)
        db.execute("CREATE INDEX purchased_order_user ON purchased_orders(user_id)")
        db.execute("CREATE INDEX orders_customer ON orders(customer, id)")
    if db.execute("PRAGMA quick_check").fetchone()[0] != "ok" or db.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("购入数据的 SQLite 完整性或用户外键校验失败")
    return users, orders


def import_database(source, target):
    if target.exists():
        raise FileExistsError("请为购入数据指定一个新的 SQLite 文件")
    target.parent.mkdir(parents=True, exist_ok=True)
    # Publish the completed file atomically and never replace an existing database.
    with TemporaryDirectory(prefix=".purchased-import-", dir=target.parent) as temporary:
        staged = Path(temporary) / "data.sqlite"
        with closing(sqlite3.connect(staged)) as db:
            counts = populate(db, source)
        os.link(staged, target)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True, help="包含 user.csv 和 order.csv 的目录")
    parser.add_argument("--db", type=Path, required=True, help="新建的本地 SQLite 文件")
    args = parser.parse_args()
    users, orders = import_database(args.data, args.db)
    print(f"已导入 {users:,} 行用户、{orders:,} 行订单到 {args.db}")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, csv.Error, sqlite3.Error) as error:
        raise SystemExit(str(error))
