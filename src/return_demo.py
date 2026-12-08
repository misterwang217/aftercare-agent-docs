"""Seed isolated demo returns and apply events from local simulated operators."""

import argparse
import json
from pathlib import Path

import logistics
import return_service as returns
import shopping_goal_demo as shopping


FIXTURES = (
    ("ORD-9800", 0, "confirmed", True), ("ORD-9807", 7, "confirmed", True),
    ("ORD-9808", 8, "confirmed", True), ("ORD-9814", 14, "confirmed", True),
    ("ORD-9815", 15, "confirmed", True), ("ORD-9816", 2, "disputed", True),
    ("ORD-9817", 2, "unmapped", True), ("ORD-9818", 2, "confirmed", False),
    ("ORD-9819", 3, "confirmed", True), ("ORD-9820", 1, "confirmed", True),
)


def seed(source, database):
    shopping.create(source, database)
    with shopping.connect(database) as db:
        now = returns.clock(db)
        for ordinal, (order, elapsed, state, paid) in enumerate(FIXTURES):
            when = now - elapsed * 86400
            created = returns.instant_text(when - 86400)
            customer = "BUY-002" if ordinal == len(FIXTURES) - 1 else "BUY-001"
            with db:
                db.execute("INSERT INTO orders VALUES (?,?,'轻便杯','已签收','已签收','模拟顺丰',?)",
                           (order, customer, "159.00" if paid else None))
                db.execute("INSERT INTO order_details VALUES (?,?)", (order, created[:10]))
                db.execute("INSERT INTO order_lines VALUES (?,'CUP-S','轻便杯','云栈模拟店','保温杯',1,NULL,'CNY',1)", (order,))
                db.execute("INSERT INTO portal_orders VALUES (?,'CUP-S',?,15900,?)", (order, created, "SIM-" + order))
            returns.set_line_facts(db, order, "CUP-S", when if state != "unmapped" else None, state,
                                   "warehouse-fixture:" + order if state != "unmapped" else None,
                                   15900 if paid else None, "sim-pay:" + order if paid else None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("seed").add_argument("--source", required=True, type=Path)
    event = commands.add_parser("event")
    event.add_argument("role", choices=("warehouse", "finance"))
    event.add_argument("case", type=int)
    event.add_argument("event_key")
    event.add_argument("action", choices=("received", "accept", "reject", "resend", "recheck_payment"))
    event.add_argument("--value", default="")
    facts = commands.add_parser("line-facts")
    facts.add_argument("order")
    facts.add_argument("line")
    facts.add_argument("state", choices=("confirmed", "disputed", "unmapped"))
    facts.add_argument("--received-at")
    facts.add_argument("--receipt-ref")
    facts.add_argument("--paid-cents", type=int)
    facts.add_argument("--payment-ref")
    args = parser.parse_args()
    if args.command == "seed":
        seed(args.source, args.db)
        return
    with shopping.connect(args.db) as db:
        if args.command == "event":
            result = returns.transition(db, args.case, args.event_key, args.role, args.action, args.value)
            print(json.dumps(result, ensure_ascii=False))
        else:
            stamp = logistics.timestamp(args.received_at) if args.received_at else None
            if args.state == "confirmed" and (stamp is None or not args.receipt_ref):
                parser.error("已核实收货须提供实际收到时间与凭证编号")
            if (args.paid_cents is None) != (args.payment_ref is None):
                parser.error("模拟实付须同时提供金额和流水编号")
            returns.set_line_facts(db, args.order, args.line, stamp, args.state, args.receipt_ref,
                                   args.paid_cents, args.payment_ref)


if __name__ == "__main__":
    main()
