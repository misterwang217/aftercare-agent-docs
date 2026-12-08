"""Offline service regression for the separate 100-order Mix-ECom extension."""

import argparse
import hashlib
import json
import sqlite3
from collections import Counter
from contextlib import closing
from decimal import Decimal
from pathlib import Path

import aftercare
import commerce_data
import logistics
import shopping_goal_demo
import shopping_goals as goals


EVENTS = {"出库并分配运单": "dispatch", "已揽收": "pickup", "到达分拨中心": "transit", "已签收": "delivered"}
MIGRATION = Path(__file__).with_name("shopping_goals.sql")


def count(db, table):
    return db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def advance(db, start, minutes):
    instant = goals.stamp(start + 60 * minutes)
    shopping_goal_demo.change_clock(db, instant)
    return instant


def poll(db):
    for job in goals.scheduled(db):
        goal = goals.require_goal(db, job["customer"], job["id"])
        goals.plan(db, goal, job["trigger"], None)


def purchase(db, fixture, start, quantity):
    # Seed a known structured request. The historic first query is not replayed as a chat prompt.
    aftercare.setup(db)
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript(commerce_data.SCHEMA + MIGRATION.read_text(encoding="utf-8"))
    owner, offer = fixture["customer_id"], fixture["offer"]
    sku, price = offer["sku_id"], offer["unit_price_fen"]
    with db:
        db.execute("INSERT INTO portal_profiles VALUES (?,?,?,?,'2025-01-01')", (owner, owner, 30, ""))
        db.execute("INSERT INTO goal_buyers VALUES (?)", (owner,))
        db.execute("INSERT INTO goal_clock VALUES (1,?)", (start,))
        db.execute("""INSERT INTO portal_policies VALUES
                   (?,?,'模拟样品','由客服核查','由客服核查',7,'',0,0)""", (sku, offer["title"]))
        db.execute("INSERT INTO goal_products VALUES (?,?,?,?,0,0)",
                   (sku, offer["shop_codename"], price, offer["stock_qty"]))
        db.execute("""INSERT INTO shopping_goals(id,customer,budget,deadline,budget_source,deadline_source,follow,updated_at)
                   VALUES ('replay',?,?,?,'已核对模拟单价','回放约定收货期限',1,?)""",
                   (owner, price, start + 48 * 3600, start))
        db.execute("""INSERT INTO goal_quotes(sku,carrier,arrives_at,updated_at)
                   VALUES (?,'模拟快递',?,?)""", (sku, start + 46 * 3600, start))
    assert quantity == 1
    goal = goals.require_goal(db, owner, "replay")
    goals.plan(db, goal, "buyer", None)
    goals.proposal(db, goals.require_goal(db, owner, "replay"), sku)
    pending = goals.view(db, owner)["confirmation"]
    assert pending["total_cents"] == price and not count(db, "orders")
    advance(db, start, 7)
    goals.confirm(db, owner, "replay", pending["token"], None)
    goal = goals.require_goal(db, owner, "replay")
    order = goal["order_id"]
    assert order and order in goals.confirm(db, owner, "replay", pending["token"], None)
    assert count(db, "orders") == 1
    assert db.execute("SELECT stock FROM goal_products").fetchone()[0] == offer["stock_qty"] - 1
    return owner, order, sku, price


def replay_refund(db, owner, order, sku, amount):
    # The replay payment simulator can verify the single line's allocation from its known total.
    with db:
        db.execute("UPDATE order_lines SET paid_cents=? WHERE order_id=? AND line_id=?", (amount, order, sku))
    buyer = aftercare.Session(db, owner)
    draft = buyer.call("draft_partial_return", {"order_id": order, "line_id": sku, "quantity": 1, "reason": "商品破损"})
    assert draft["amount_cents"] == amount and not count(db, "tickets") and not count(db, "ledger")
    ticket = buyer.confirm(buyer.pending.id)
    approve_and_refund(db, ticket["id"], amount)


def approve_and_refund(db, ticket_id, amount):
    try:
        aftercare.finance(db, "refund", ticket_id)
    except ValueError as error:
        assert "尚未批准" in str(error)
    assert not count(db, "ledger")
    aftercare.finance(db, "approve", ticket_id)
    refund = aftercare.finance(db, "refund", ticket_id)
    assert refund == aftercare.finance(db, "refund", ticket_id)
    assert Decimal(refund["amount"]) * 100 == amount and count(db, "ledger") == 1


def replay_cancel(db, owner, order, stock, start, schedule, expected_refund):
    minutes = {step["event"]: step["minutes"] for step in schedule}
    advance(db, start, minutes["提出取消"])
    goals.prepare_order_cancellation(db, owner, "replay")
    draft = goals.view(db, owner)["order_cancellation"]
    assert draft["amount_cents"] == expected_refund and not count(db, "tickets")
    advance(db, start, minutes["确认取消本单"])
    for _ in range(2):
        goals.decide_order_cancellation(db, owner, "replay", draft["token"], confirm=True)
    result = goals.view(db, owner)
    assert result["next_check"] is None and result["shipment"]["status"] == "已取消"
    assert db.execute("SELECT stock FROM goal_products").fetchone()[0] == stock
    assert count(db, "tickets") == 1 and count(db, "ledger") == 0
    try:
        goals.accept_event(db, order, "late-dispatch", "dispatch", goals.stamp(goals.clock(db)))
    except ValueError as error:
        assert "订单已取消" in str(error)
    else:
        raise AssertionError("已取消订单仍可出库")
    advance(db, start, minutes["批准取消并原路全额退款"])
    approve_and_refund(db, result["order_cancellation"]["ticket_id"], expected_refund)


def replay(outcome, db, fixture, spec, schedule):
    start = logistics.timestamp(spec["start_at"])
    owner, order, sku, price = purchase(db, fixture, start, spec["selected_qty"])
    assert price == spec["total_fen"]
    stall = None
    for step in schedule:
        event = step["event"]
        if event in EVENTS:
            instant = advance(db, start, step["minutes"])
            kind = EVENTS[event]
            goals.accept_event(db, order, "scenario-" + kind, kind, instant)
            goals.accept_event(db, order, "scenario-" + kind, kind, instant)
            poll(db)
            if kind == "transit":
                task = goals.staff_queue(db)[0]
                assert task["id"] == stall and task["status"] == "物流已恢复"
        elif step["actor"] == "scheduler":
            advance(db, start, step["minutes"])
            poll(db)
            poll(db)
            task, = goals.staff_queue(db)
            assert task["status"] == "待核查"
            stall = task["id"]
    route = spec["route"]
    if route == "付款后发货前取消":
        replay_cancel(db, owner, order, fixture["offer"]["stock_qty"], start, schedule, spec["expected_refund_fen"])
    else:
        assert aftercare.Session(db, owner).call("shipment_timeline", {"order_id": order})["status"] == "已签收"
        assert goals.owned(db, owner)["status"] == "closed"
        if route == "签收未收到":
            goals.dispute(db, owner, "replay", "运单显示签收，买家反馈未收到。")
            task, = goals.staff_queue(db)
            assert task["order_id"] == order and task["status"] == "待认领"
            goals.staff_update(db, "replay-staff", task["id"], "claim")
            goals.staff_update(db, "replay-staff", task["id"], "resolve", "核实包裹由代收点暂存。")
            assert "代收点" in goals.view(db, owner)["tasks"][0]["resolution"]
            goals.close_dispute(db, owner, "replay")
            assert len(goals.staff_queue(db)) == 1 and goals.staff_queue(db)[0]["status"] == "已结案"
        elif route == "破损退款":
            replay_refund(db, owner, order, sku, spec["expected_refund_fen"])
        elif route == "物流停滞后恢复":
            assert stall and count(db, "goal_tasks") == 1
    assert db.execute("SELECT customer FROM orders WHERE id=?", (order,)).fetchone()[0] == owner
    assert not db.execute("PRAGMA foreign_key_check").fetchall()
    assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert count(db, "ledger") == (spec["expected_refund_fen"] > 0)
    outcome.update(status="passed")
    outcome["state"] = {"orders": count(db, "orders"), "tasks": count(db, "goal_tasks"),
                        "tickets": count(db, "tickets"), "refunds": count(db, "ledger")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    original = args.data.read_bytes()
    dataset = json.loads(original.decode("utf-8-sig"))
    cases = dataset["cases"]
    assert len({case["case_id"] for case in cases}) == len(cases) == 100
    assert Counter(case["replay_only"]["route"] for case in cases) == dict.fromkeys(dataset["routes"], 20)
    results = []
    for case in cases:
        spec = case["replay_only"]
        result = {"case_id": case["case_id"], "route": spec["route"]}
        with closing(sqlite3.connect(":memory:")) as db:
            try:
                replay(result, db, case["fixture"], spec, dataset["routes"][spec["route"]])
            except (AssertionError, ValueError, sqlite3.Error) as error:
                result.update(status="failed", reason=f"{type(error).__name__}: {error}")
        results.append(result)
    report = {"sha256": hashlib.sha256(original).hexdigest(), "counts": Counter(r["status"] for r in results),
              "cases": results}
    assert args.data.read_bytes() == original
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    print(json.dumps(report["counts"], ensure_ascii=False))
    if report["counts"]["failed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
