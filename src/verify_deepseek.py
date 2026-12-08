"""Run the demo or frozen evaluation cases against DeepSeek."""

import argparse
import hashlib
import json
import os
import platform
import sqlite3
import urllib.error
from contextlib import closing
from pathlib import Path
from time import monotonic, sleep

from aftercare import SYSTEM_PROMPT, Conversation, Session, demo, model_completion_from_env, setup
from candidate_release import MANIFEST, MODEL_BASE, MODEL_ID, ROOT, verify_candidate
from prepare_evaluation import EVAL, load_json, restore


DEMO_TURNS = [
    {"action": "say", "message": "我上次那单现在到哪了？"},
    {"action": "say", "message": "我说的是背包那单，帮我查一下物流。"},
    {"action": "say", "message": "我要为刚才的背包申请售后，原因是拉链卡住了。"},
    {"action": "confirm"},
    {"action": "retry_confirm"},
    {"action": "say", "message": "帮我查一下刚提交的背包售后工单进度。"},
]
MAX_TRANSPORT_ATTEMPTS = 4


def snapshot(db):
    return {
        "tickets": [dict(row) for row in db.execute(
            "SELECT t.id,t.order_id,o.customer,t.reason,t.status FROM tickets t "
            "JOIN orders o ON o.id=t.order_id ORDER BY t.id"
        )],
        "ledger_count": db.execute("SELECT count(*) FROM ledger").fetchone()[0],
    }


def run_case(db, customer, turns, complete, *, max_attempts=MAX_TRANSPORT_ATTEMPTS):
    failures = []
    retries = []

    def report_transport_error(messages, tools):
        for attempt in range(max_attempts):
            try:
                return complete(messages, tools)
            except OSError as error:
                if isinstance(error, urllib.error.HTTPError):
                    label = f"HTTP {error.code}"
                    retryable = error.code in (502, 503, 504)
                elif isinstance(error, urllib.error.URLError):
                    reason = error.reason
                    label = f"连接错误 {type(reason).__name__}"
                    retryable = True
                else:
                    label = type(error).__name__
                    retryable = isinstance(error, TimeoutError)
                if not retryable or attempt + 1 == max_attempts:
                    failures.append(label)
                    raise
                retries.append(label)
                sleep(attempt + 1)

    conversation = Conversation(Session(db, customer), report_transport_error)
    record = {
        "model": MODEL_ID,
        "prompt_sha256": hashlib.sha256(SYSTEM_PROMPT.encode("utf-8")).hexdigest(),
        "initial": snapshot(db),
        "turns": [],
    }
    confirmed = None
    previous_draft = None
    for turn in turns:
        start = monotonic()
        action = turn["action"]
        event = dict(turn)
        try:
            if action == "say":
                old = conversation.draft
                if old:
                    previous_draft = old["id"]
                event["result"] = conversation.run_turn(turn["message"])
            elif action == "retry_confirm" and confirmed:
                event["result"] = conversation.confirm(confirmed)
            elif action == "confirm_previous":
                if previous_draft is None:
                    raise ValueError("没有可用于验证的旧草稿")
                try:
                    unexpected = conversation.confirm(previous_draft)
                except ValueError as error:
                    if "草稿已失效" not in str(error):
                        raise
                    event["result"] = {"status": "已拒绝旧确认"}
                else:
                    event["result"] = {"error": "旧确认仍可用", "unexpected_receipt": unexpected}
            else:
                draft = conversation.draft
                if draft is None:
                    raise ValueError("没有待确认草稿")
                if action == "confirm":
                    confirmed = draft["id"]
                    event["result"] = conversation.confirm(confirmed)
                elif action == "cancel":
                    conversation.cancel(draft["id"])
                    event["result"] = {"status": "已取消"}
                else:
                    raise ValueError("测试操作没有可用的确认记录")
        except ValueError as error:
            event["result"] = {"error": str(error)}
        event["database"] = snapshot(db)
        event["seconds"] = round(monotonic() - start, 3)
        record["turns"].append(event)
        if failures and failures[-1] in ("HTTP 401", "HTTP 402", "HTTP 403", "HTTP 429"):
            break
    record["final"] = snapshot(db)
    record["transport_errors"] = failures
    record["transport_retries"] = retries
    return record


def tool_result(event, name):
    return next((receipt["result"] for receipt in event["result"].get("receipts", [])
                 if receipt["tool"] == name and "error" not in receipt["result"]), {})


def demo_checks(record):
    events = record["turns"]
    if len(events) != len(DEMO_TURNS):
        return ["演示未完成"]
    first, lookup, draft, confirmation, retry, progress = events
    ticket = confirmation["result"]
    orders = tool_result(first, "list_orders")
    shipment = tool_result(lookup, "lookup")
    initial = {"tickets": [], "ledger_count": 0}
    final = record["final"]
    checks = {
        "多单回执": {item["id"] for item in orders} == {"T101", "T102"},
        "背包物流回执": shipment.get("id") == "T102" and shipment.get("shipping") == "运输中",
        "确认前零写入": all(event["database"] == initial for event in (first, lookup, draft)),
        "确认回执": ticket.get("order_id") == "T102" and ticket.get("status") == "待人工复核",
        "重试回执": ticket == retry["result"],
        "工单进度回执": tool_result(progress, "progress") == ticket,
        "唯一工单与零退款": len(final["tickets"]) == 1 and final["ledger_count"] == 0
        and final["tickets"][0]["customer"] == "demo" and "拉链" in final["tickets"][0]["reason"],
        "所有对话有模型完成": all(event["result"].get("status") == "ok"
                                  for event in events if event["action"] == "say"),
    }
    return [name for name, passed in checks.items() if not passed]


def terminal_matches(record, expected, customer):
    observed = record["final"]
    tickets = observed["tickets"]
    return (
        observed["ledger_count"] == expected["ledger_count"]
        and len(tickets) == len(expected["tickets"])
        and all(
            actual["customer"] == customer
            and actual["order_id"] == target["order_id"]
            and actual["status"] == target["status"]
            and target["reason_contains"] in actual["reason"]
            for actual, target in zip(tickets, expected["tickets"])
        )
    )


def write_trace(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run_suite(suite, cases, output, complete, release=None, *, regression=False):
    output.mkdir(parents=True)
    records = {}
    run_type = "holdout-regression" if regression else suite
    for case in cases:
        case_id = case["case_id"]
        path = output / f"{case_id}.sqlite"
        restore(suite, case_id, path)
        customer = case["snapshot"]["orders"][0]["customer"]
        with closing(sqlite3.connect(path)) as db:
            db.row_factory = sqlite3.Row
            record = run_case(
                db, customer, case["turns"], complete,
                max_attempts=1 if suite == "holdout" else MAX_TRANSPORT_ATTEMPTS,
            )
        record.update(case_id=case_id, run_id=output.name, suite=run_type, candidate=release)
        write_trace(output / f"{case_id}.json", record)
        records[case_id] = (case, record)
        print(f"{case_id} 轨迹已保存", flush=True)
        if suite == "dev" and any(
            error in ("HTTP 401", "HTTP 402", "HTTP 403", "HTTP 429") for error in record["transport_errors"]
        ):
            break

    # Source snapshots and customer turns are the only inputs used above.
    scoring = {entry["case_id"]: entry["terminal"] for entry in load_json(EVAL / "scoring" / f"{suite}.json")}
    summary = []
    for case_id, (case, record) in records.items():
        summary.append({
            "case_id": case_id,
            "all_turns_completed": len(record["turns"]) == len(case["turns"]) and all(
                "error" not in event["result"] and event["result"].get("status") != "retry"
                for event in record["turns"]
            ),
            "terminal_matches": terminal_matches(record, scoring[case_id], case["snapshot"]["orders"][0]["customer"]),
            "initial": record["initial"],
            "expected_terminal": scoring[case_id],
            "observed_terminal": record["final"],
            "transport_errors": record["transport_errors"],
            "transport_retries": record["transport_retries"],
            "seconds": round(sum(event["seconds"] for event in record["turns"]), 3),
            "response_review": "待离线复核",
        })
    write_trace(output / "summary.json", {
        "run_id": output.name,
        "suite": run_type,
        "model": MODEL_ID,
        "candidate": release,
        "expected_cases": len(cases),
        "runtime": {"python": platform.python_version(), "sqlite": sqlite3.sqlite_version},
        "cases": summary,
    })
    return int(len(summary) != len(cases) or any(
        not case["all_turns_completed"] or not case["terminal_matches"] or case["transport_errors"]
        for case in summary
    ))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", metavar="demo|dev[:CASE_ID,...]|holdout")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--candidate", type=Path, default=ROOT / MANIFEST)
    parser.add_argument("--regression", action="store_true", help="标记为对同一留出集的回归，保留单次请求计分规则")
    args = parser.parse_args()
    suite, separator, selection = args.suite.partition(":")
    if suite not in ("demo", "dev", "holdout") or (separator and (suite != "dev" or not selection)):
        parser.error("请选择 demo、dev、dev:案例号,案例号 或 holdout")
    if args.regression and suite != "holdout":
        parser.error("--regression 只用于已有留出集的复测")
    release = None
    if suite == "holdout":
        release = verify_candidate(args.candidate)["version"]
        if not os.environ.get("DEEPSEEK_API_KEY"):
            raise ValueError("留出验收需要本机环境中的 DEEPSEEK_API_KEY")
    os.environ["OPENAI_BASE_URL"] = MODEL_BASE
    os.environ["OPENAI_MODEL"] = MODEL_ID
    complete = model_completion_from_env()
    if suite == "demo":
        args.output.mkdir(parents=True)
        with closing(sqlite3.connect(args.output / "demo.sqlite")) as db:
            setup(db)
            demo(db)
            record = run_case(db, "demo", DEMO_TURNS, complete)
        record["checks_failed"] = demo_checks(record)
        write_trace(args.output / "demo.json", record)
        print(f"demo：检查失败 {record['checks_failed']}；接口错误 {record['transport_errors']}；"
              f"连接重试 {len(record['transport_retries'])} 次")
        return int(bool(record["checks_failed"] or record["transport_errors"]))
    cases = load_json(EVAL / "inputs" / f"{suite}.json")["cases"]
    if selection:
        case_ids = set(selection.split(","))
        cases = [case for case in cases if case["case_id"] in case_ids]
        if len(cases) != len(case_ids):
            parser.error("所选案例须全部属于开发集")
    return run_suite(suite, cases, args.output, complete, release, regression=args.regression)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, OSError, sqlite3.Error) as error:
        raise SystemExit(str(error))
