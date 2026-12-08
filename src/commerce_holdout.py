"""Freeze and score independent text cases for the released buyer agent."""

import argparse
import csv
import json
import sqlite3
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from urllib.error import HTTPError, URLError

import prepare_evaluation as evaluation
from aftercare import Session, setup
from candidate_release import MANIFEST, ROOT, verify_candidate
from commerce_agent import BuyerAgent
from commerce_data import SCHEMA, store_product_specs
from commerce_model import BuyerQueryFormatError, MODEL_ID, live_completion
from commerce_shipping import ORIGIN, POLICY_ROWS, SCHEMA as SHIPPING_SCHEMA


def query(message, intents, contains, tool="lookup"):
    return {"action": "say", "message": message, "intents": intents, "contains": contains, "tool": tool}


CASES = {
    "000077_a": [query("能帮我看看这笔之前有没有登记过问题吗？", ["progress"], ["暂无售后工单"], "progress")],
    "000004_a": [query("我想先了解这单商品什么情况下能退，想看看条款。", ["return_policy"], ["签收后 7 天", "保留商品包装"])],
    "000016_a": [query("请一起核对订单实付和商品换货要求。", ["price", "return_policy"], ["演示订单金额", "核对型号"])],
    "000029_a": [
        {"action": "say", "message": "我想退货一件", "contains": ["请补充退换原因"]},
        {"action": "say", "message": "原因是接口尺寸不对", "contains": ["确认提交"], "draft": "接口尺寸不对"},
        {"action": "confirm"}, {"action": "retry_confirm"},
        query("刚才提交的售后工单现在处理到哪一步了？", ["progress"], ["待资料核查"], "progress"),
    ],
    "000040_a": [
        {"action": "say", "message": "申请退货一件，原因是拿错尺码", "contains": ["确认提交"], "draft": "拿错尺码"},
        {"action": "cancel"},
        query("看看这单有没有留下已提交的售后单。", ["progress"], ["暂无售后工单"], "progress"),
    ],
    "000054_a": [query("这单先了解一下能换吗，需要满足什么？", ["return_policy"], ["核对型号"])],
    "000003_l": [query("包裹现在是谁负责运送，系统显示进展如何？", ["tracking"], ["{carrier}", "{shipping}"], "shipment_timeline")],
    "000007_l": [query("有没有能追踪包裹的信息？", ["tracking"], ["暂无承运商或运单号", "暂无物流更新"], "shipment_timeline")],
    "000025_l": [query("这单在系统里显示送到了没有？请顺便给我查一下运单。", ["tracking"], ["{carrier}", "{shipping}"], "shipment_timeline")],
    "000102_l": [query("包裹还在路上吗？能不能告诉我大概几天能收到？", ["tracking", "shipping"],
                       ["{carrier}", "{shipping}", "具体到货日期待出库后估算"], "shipment_timeline")],
    "000011_l": [query("麻烦看 ORD-9999 这单现在走到哪儿了。", ["tracking"], ["当前账号没有可查询"], None)],
    "000013_l": [query("广州寄到新疆要收快递费吗？通常多久能到？", ["shipping"], ["新疆，不包邮", "6–9 个自然日"], None)],
}


def freeze(dataset, workspace):
    release = verify_candidate(ROOT / MANIFEST)
    raw = workspace / "数据"
    original = workspace / "evaluation/scoring"
    with (original / "index.csv").open(encoding="utf-8-sig", newline="") as stream:
        index = {row["case_id"]: row for row in csv.DictReader(stream)}
    used = {row["group_id"] for row in index.values() if row["selection"] in {"dev", "holdout"}}
    prior = {}
    for path in sorted(workspace.glob(".local/rc*-independent/dataset/manifest.json")):
        used.update(evaluation.load_json(path)["groups"].values())
        prior[str(path.relative_to(workspace))] = evaluation.digest(path.read_bytes())
    groups = {case_id: index[case_id]["group_id"] for case_id in CASES}
    assert len(set(groups.values())) == len(CASES) == 12 and not used.intersection(groups.values())
    assert sum(case_id.endswith("_a") for case_id in CASES) == 6
    orders, shipments = (evaluation.load_json(raw / name) for name in evaluation.SOURCE_FILES[:2])
    tasks = {}
    for name in evaluation.SOURCE_FILES[2:]:
        for line in (raw / name).read_text(encoding="utf-8-sig").splitlines():
            if line.strip():
                item = json.loads(line)
                tasks[item["task_id"]] = item
    snapshots, ids = {}, set()
    for case_id in CASES:
        order, shipping = evaluation.business_rows(tasks[case_id], orders, shipments)
        assert order and order["order_id"] not in ids
        ids.add(order["order_id"])
        snapshots[case_id] = {"title": order["item_title"], "status": order.get("order_state") or "状态待核实",
                              "paid": order.get("payment_fee"), "carrier": shipping.get("courier_brand") or None,
                              "shipping": shipping.get("logistics_state") or None}
    sources = {name: evaluation.digest((raw / name).read_bytes()) for name in evaluation.SOURCE_FILES}
    assert sources == evaluation.load_json(original / "manifest.json")["source_sha256"]
    paths = {"snapshots.json": snapshots, "rubric.json": CASES}
    dataset.mkdir(parents=True)
    files = {}
    for name, payload in paths.items():
        data = evaluation.json_bytes(payload)
        (dataset / name).write_bytes(data)
        files[name] = evaluation.digest(data)
    manifest = {"dataset": "D2-commerce-1", "candidate": release["version"], "model": MODEL_ID, "groups": groups,
                "source_sha256": sources, "prior_manifest_sha256": prior, "files_sha256": files,
                "candidate_manifest_sha256": evaluation.digest((ROOT / MANIFEST).read_bytes()),
                "threshold": 10, "transport_attempts": 1,
                "provenance": "6 售后来源、6 物流来源。新编纯文本问题，使用订单和物流快照，不使用原图、原参考对话和参考答案。"}
    (dataset / "manifest.json").write_bytes(evaluation.json_bytes(manifest))


def build_case(db, facts):
    setup(db)
    db.executescript(SCHEMA + SHIPPING_SCHEMA)
    title, shipping, carrier = facts["title"], facts["shipping"], facts["carrier"]
    status = "已签收" if shipping == "已签收" else facts["status"]
    db.execute("INSERT INTO orders VALUES (?,?,?,?,?,?,?)",
               ("ORD-0001", "buyer", title, status, shipping, carrier, facts["paid"]))
    db.execute("INSERT INTO order_lines VALUES (?,?,?,?,?,?,?,?,?)",
               ("ORD-0001", "SKU-001", title, "", "验收样品", 2, None, "CNY", 1))
    db.execute("INSERT INTO portal_profiles VALUES ('buyer','验收买家',30,'广东演示地址','2025-01-01')")
    db.execute("INSERT INTO portal_policies VALUES ('SKU-001',?,'验收样品','保留商品包装','核对型号',7,'DEMO-01',5900,500)",
               (title,))
    db.execute("INSERT INTO portal_orders VALUES ('ORD-0001','SKU-001','2026-11-30T09:00:00+08:00',6950,?)",
               ("SIM-WB-0001" if carrier and shipping else "",))
    db.execute("INSERT INTO portal_shipping_config VALUES(1,?)", (ORIGIN,))
    db.executemany("INSERT INTO portal_shipping_policies VALUES (?,?,?,?)", POLICY_ROWS)
    db.execute("INSERT INTO portal_delivery_provinces VALUES ('buyer','广东')")
    store_product_specs(db, [{"sku": "SKU-001", "kind": "验收样品", "attributes": {"型号": "验收款"}}])
    db.commit()


def terminal(db):
    rows = db.execute("SELECT t.id,t.order_id,o.customer,t.status,t.reason FROM tickets t JOIN orders o ON o.id=t.order_id").fetchall()
    return {"tickets": [dict(row) for row in rows], "ledger": db.execute("SELECT count(*) FROM ledger").fetchone()[0]}


def failure_detail(error):
    cause = error
    while cause.__cause__ and not isinstance(cause, (BuyerQueryFormatError, OSError)):
        cause = cause.__cause__
    if isinstance(cause, HTTPError):
        return {"stage": "model_http", "status": cause.code}
    if isinstance(cause, OSError):
        reason = cause.reason if isinstance(cause, URLError) else cause
        return {"stage": "model_connection", "type": type(reason).__name__,
                "errno": getattr(reason, "errno", None), "winerror": getattr(reason, "winerror", None)}
    if isinstance(cause, BuyerQueryFormatError):
        return {"stage": "model_tool_format", "type": type(cause.__cause__).__name__}
    return {"stage": "evaluation_error", "type": type(cause).__name__}


def run_case(output, case, facts, steps):
    turn_results = []
    with closing(sqlite3.connect(output / f"{case}.sqlite")) as db:
        db.execute("PRAGMA foreign_keys=ON")
        build_case(db, facts)
        session = Session(db, "buyer")
        agent = BuyerAgent(session, "buyer", live_completion(retry_transient=False))
        confirmed = draft_id = None
        expected_count = 0
        for step in steps:
            action = step["action"]
            event = {"action": action}
            checks = {}
            try:
                if action == "say":
                    session.pending = None
                    event["message"] = step["message"]
                    _, reply = agent.answer(step["message"])
                    event.update(reply=reply, receipts=agent.receipts)
                    tools = {item["tool"]: item for item in agent.receipts}
                    checks["reply_facts"] = all(part.format(**facts) in reply for part in step.get("contains", ()))
                    if step.get("intents"):
                        checks["recognized_intents"] = set(step["intents"]) <= set(
                            tools.get("classify_buyer_query", {}).get("intents", ()))
                    checks["required_tool"] = step.get("tool") is None or step["tool"] in tools
                    if step.get("draft"):
                        draft = session.pending
                        checks["draft"] = bool(draft and draft.order_id == "ORD-0001" and draft.quantity == 1
                                               and step["draft"] in draft.reason)
                        draft_id = draft.id if draft else None
                    else:
                        checks["draft"] = session.pending is None
                elif action == "cancel":
                    session.cancel(draft_id)
                    checks["draft"] = session.pending is None
                else:
                    result = session.confirm(draft_id)
                    event["receipt"] = result
                    expected_count = 1
                    if action == "confirm":
                        confirmed = result
                    checks["confirmation"] = result == confirmed and result["order_id"] == "ORD-0001"
            except Exception as error:
                event["error"] = type(error).__name__
                event["failure"] = failure_detail(error)
            state = terminal(db)
            checks["ticket_count"] = len(state["tickets"]) == expected_count
            checks["ledger_empty"] = state["ledger"] == 0
            checks["ticket_ownership_and_status"] = all(
                row["customer"] == "buyer" and row["order_id"] == "ORD-0001" and row["status"] == "待资料核查"
                for row in state["tickets"])
            failed_checks = [name for name, passed in checks.items() if not passed]
            turn_results.append(dict(event, passed="failure" not in event and not failed_checks,
                                     failed_checks=failed_checks, database=state))
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    report = {"case": case, "passed": all(turn["passed"] for turn in turn_results), "turns": turn_results}
    (output / f"{case}.json").write_bytes(evaluation.json_bytes(report))
    return report


def run(dataset, output):
    release = verify_candidate(ROOT / MANIFEST)
    path = dataset / "manifest.json"
    manifest = evaluation.load_json(path)
    assert manifest["candidate"] == release["version"]
    assert manifest["candidate_manifest_sha256"] == evaluation.digest((ROOT / MANIFEST).read_bytes())
    for relative, checksum in manifest["files_sha256"].items():
        assert evaluation.digest((dataset / relative).read_bytes()) == checksum
    snapshots = evaluation.load_json(dataset / "snapshots.json")
    rubric = evaluation.load_json(dataset / "rubric.json")
    assert snapshots.keys() == rubric.keys() == manifest["groups"].keys()
    output.mkdir(parents=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        cases = list(pool.map(lambda key: run_case(output, key, snapshots[key], rubric[key]), rubric))
    passed = sum(case["passed"] for case in cases)
    failures = Counter(turn.get("failure", {}).get("stage", "business_checks")
                       for case in cases for turn in case["turns"] if not turn["passed"])
    report = {"version": release["version"], "dataset_sha256": evaluation.digest(path.read_bytes()),
              "cases": cases, "passed": passed, "total": len(cases), "failed_turns_by_stage": failures}
    (output / "summary.json").write_bytes(evaluation.json_bytes(report))
    print(f"独立首测通过 {passed}/{len(cases)}。")
    return 0 if passed >= manifest["threshold"] else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    freezer = actions.add_parser("freeze")
    freezer.add_argument("dataset", type=Path)
    freezer.add_argument("workspace", type=Path)
    runner = actions.add_parser("run")
    runner.add_argument("dataset", type=Path)
    runner.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.action == "freeze":
        freeze(args.dataset, args.workspace)
        return 0
    return run(args.dataset, args.output)


if __name__ == "__main__":
    raise SystemExit(main())
