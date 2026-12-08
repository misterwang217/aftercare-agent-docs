"""Create an isolated cup demo and deliver explicit simulated clock and carrier events."""

import argparse
import sqlite3
from contextlib import closing
from pathlib import Path

import logistics
import return_service as returns
import shopping_goals as goals
from partial_returns import begin_write


PRODUCTS = (("CUP-S", "轻便杯", 15900, 350, 180), ("CUP-L", "大容量杯", 17900, 750, 350),
            ("CUP-M", "中容量杯", 12900, 500, 260))
DEFAULT_ETA = "2026-12-09T18:00:00+08:00"


def connect(path, mode="rw"):
    db = sqlite3.connect(path.resolve().as_uri() + f"?mode={mode}", uri=True, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return closing(db)


def seed(db):
    goals.install(db)
    returns.install(db)
    with db:
        begin_write(db)
        now = logistics.timestamp(goals.START)
        db.execute("INSERT INTO goal_clock VALUES (1,?)", (now,))
        for number in range(1, 4):
            entry = db.execute("SELECT customer FROM portal_accounts WHERE username=? AND role='buyer'",
                               (f"BUY-{number:03d}",)).fetchone()
            if not entry:
                raise ValueError("种子需包含现有演示买家 BUY-001 至 BUY-003。")
            owner = entry["customer"]
            db.execute("INSERT INTO goal_buyers VALUES (?)", (owner,))
            if number < 3:
                pref, quote = ("light", "出差喜欢轻便") if number == 1 else ("large", "我更看重大容量")
                db.execute("""INSERT INTO goal_preferences(customer,preference,scope,quote,effective_at)
                              VALUES (?,?,'self',?,?)""", (owner, pref, quote, now - 86400))
        for sku, title, price, ml, grams in PRODUCTS:
            db.execute("""INSERT INTO portal_policies(product_id,title,category,days,return_terms,exchange_terms,
                                                      coupon_code,coupon_min_cents,coupon_cents)
                          VALUES (?,?,'保温杯',7,'请提交客服核查。','请提交客服核查。','',0,0)""", (sku, title))
            db.execute("INSERT INTO goal_products VALUES (?,?,?,8,?,?)", (sku, goals.SHOP, price, ml, grams))
            db.execute("INSERT INTO goal_quotes(sku,carrier,arrives_at,updated_at) VALUES (?,'模拟顺丰',?,?)",
                       (sku, logistics.timestamp(DEFAULT_ETA), now))
        returns.seed_cup_policy(db)


def create(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    with connect(source, "ro") as original, target.open("xb"), connect(target) as output:
        original.backup(output)
        seed(output)


def change_clock(db, value):
    instant = logistics.timestamp(value)
    with db:
        begin_write(db)
        if instant < goals.clock(db):
            raise ValueError("模拟时钟不能倒退。")
        db.execute("UPDATE goal_clock SET instant=? WHERE id=1", (instant,))


def new_quote(db, sku, *, arrival=None, dispatch_hours=None):
    eta = logistics.timestamp(arrival) if arrival else None
    with db:
        db.execute("""INSERT INTO goal_quotes(sku,carrier,arrives_at,dispatch_hours,updated_at)
                      VALUES (?,'模拟顺丰',?,?,?)""", (sku, eta, dispatch_hours, goals.clock(db)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    commands = parser.add_subparsers(dest="operation", required=True)
    commands.add_parser("seed").add_argument("--source", type=Path, required=True)
    commands.add_parser("clock").add_argument("instant")
    event = commands.add_parser("event")
    event.add_argument("order_id")
    event.add_argument("event_id")
    event.add_argument("kind", choices=("dispatch", "pickup", "transit", "delivered"))
    event.add_argument("instant")
    quote = commands.add_parser("quote")
    quote.add_argument("sku")
    fact = quote.add_mutually_exclusive_group(required=True)
    fact.add_argument("--arrival")
    fact.add_argument("--dispatch-hours", type=int)
    stock = commands.add_parser("stock")
    stock.add_argument("sku")
    stock.add_argument("quantity", type=int)
    args = parser.parse_args()
    if args.operation == "seed":
        create(args.source, args.db)
    else:
        with connect(args.db) as db:
            if args.operation == "clock":
                change_clock(db, args.instant)
            elif args.operation == "event":
                print(goals.accept_event(db, args.order_id, args.event_id, args.kind, args.instant))
            elif args.operation == "quote":
                new_quote(db, args.sku, arrival=args.arrival, dispatch_hours=args.dispatch_hours)
            elif args.operation == "stock":
                with db:
                    db.execute("UPDATE goal_products SET stock=? WHERE sku=?", (args.quantity, args.sku))


if __name__ == "__main__":
    main()
