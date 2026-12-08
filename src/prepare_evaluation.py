"""Freeze the D2 evaluation fixtures, or restore one case from runtime inputs."""

import argparse
import csv
import hashlib
import io
import json
import re
import sqlite3
import unicodedata
from contextlib import closing
from difflib import SequenceMatcher
from itertools import combinations
from pathlib import Path

from aftercare import setup
from project_paths import ROOT


EVAL = ROOT / "evaluation"
RAW = ROOT / "数据"
SOURCE_FILES = (
    "order_database.json.txt",
    "logistics_database.json.txt",
    "eval_gt_a.json",
    "eval_gt_l.json",
)
SPLIT_COUNTS = {"dev": 4, "holdout": 6}
POLICY = "DEMO-1"
VERSION = "D2-v1"
ORDER_ID = "CASE-ORDER"
CUSTOMER = "case-customer"
ACTIONS = {"say", "confirm", "cancel", "retry_confirm", "confirm_previous"}
ORDER_COLUMNS = ("id", "customer", "title", "status", "shipping", "carrier", "paid")
USER_TURNS = re.compile(r"^User:\s*(.*?)(?=^(?:User|Assistant):|\Z)", re.M | re.S)
IMAGE_MARKER = re.compile(r"<image>|\[image\]|!\[|[（(]图片[）)]", re.I)


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def normalized(text):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", text)).casefold()


def similar(left, right, cutoff):
    match = SequenceMatcher(None, left, right, autojunk=False)
    return match.real_quick_ratio() >= cutoff and match.quick_ratio() >= cutoff and match.ratio() >= cutoff


def task_groups(tasks, choices):
    """Use connected groups so chains of near duplicates stay together."""
    parents = {case_id: case_id for case_id in tasks}

    def root(case_id):
        while parents[case_id] != case_id:
            parents[case_id] = parents[parents[case_id]]
            case_id = parents[case_id]
        return case_id

    signatures = {}
    shared = {}
    for case_id, task in tasks.items():
        ref = task["database"]
        first = normalized(task["first_query"])
        user_dialogue = normalized(" ".join(USER_TURNS.findall(task["conversation"])))
        signatures[case_id] = first, user_dialogue
        keys = {
            "order": ref.get("order_id"),
            "snapshot": task.get("snapshot_id"),
            "first": first if len(first) >= 6 else "",
            "dialogue": normalized(task["conversation"]),
            "intent": choices.get(case_id, {}).get("intent_group"),
        }
        for key, value in keys.items():
            if value:
                representative = shared.setdefault((key, value), case_id)
                parents[root(case_id)] = root(representative)

    for left, right in combinations(signatures, 2):
        first_left, user_left = signatures[left]
        first_right, user_right = signatures[right]
        if min(len(first_left), len(first_right)) < 8 or min(len(user_left), len(user_right)) < 16:
            continue
        if root(left) != root(right) and similar(first_left, first_right, 0.84) and similar(user_left, user_right, 0.82):
            parents[root(right)] = root(left)

    representatives = {}
    for case_id in sorted(tasks):
        representatives.setdefault(root(case_id), case_id)
    return {case_id: representatives[root(case_id)] for case_id in tasks}


def business_rows(task, orders, shipments):
    ref = task["database"]
    order_id = ref.get("order_id")
    order = orders.get(order_id)
    if not order or order.get("order_id") != order_id:
        return None, None
    item_id = ref.get("item_id")
    if item_id and order.get("item_id") and order["item_id"] != item_id:
        return None, None
    shipping = shipments.get(ref.get("logistics_id"), {})
    if shipping.get("order_id") != order_id:
        shipping = {}
    return order, shipping


def runtime_case(plan, order, shipping):
    turns = []
    for turn in plan["turns"]:
        action = turn["action"]
        if action not in ACTIONS or not turn["check"].strip():
            raise ValueError(f"{plan['case_id']} 的操作或评分条件无效")
        if action == "say":
            message = turn["message"]
            if not message.strip():
                raise ValueError(f"{plan['case_id']} 的客户消息为空")
            turns.append({"action": action, "message": message})
        else:
            turns.append({"action": action})
    return {
        "case_id": plan["case_id"],
        "snapshot": {
            "orders": [{
                "id": ORDER_ID,
                "customer": CUSTOMER,
                "title": order["item_title"],
                "status": order.get("order_state") or None,
                "shipping": shipping.get("logistics_state") or None,
                "carrier": shipping.get("courier_brand") or None,
                "paid": order.get("payment_fee") or None,
            }],
            "tickets": [],
            "ledger": [],
        },
        "turns": turns,
    }


def frozen_files(raw):
    orders, shipments = (load_json(raw / filename) for filename in SOURCE_FILES[:2])
    tasks = {}
    for filename in SOURCE_FILES[2:]:
        for line in (raw / filename).read_text(encoding="utf-8-sig").splitlines():
            if line.strip():
                task = json.loads(line)
                case_id = task["task_id"]
                if case_id in tasks:
                    raise ValueError(f"重复任务编号 {case_id}")
                tasks[case_id] = task

    plans = {split: load_json(EVAL / "scoring" / f"{split}.json") for split in SPLIT_COUNTS}
    choices = {}
    for split, entries in plans.items():
        counts = {kind: sum(plan["case_id"].endswith(f"_{kind}") for plan in entries) for kind in ("a", "l")}
        if list(counts.values()) != [SPLIT_COUNTS[split]] * 2 or sum(counts.values()) != len(entries):
            raise ValueError(f"{split} 的售后／物流案例数不符合冻结配额")
        for plan in entries:
            case_id = plan["case_id"]
            if case_id not in tasks or case_id in choices:
                raise ValueError(f"冻结任务无效或重复 {case_id}")
            choices[case_id] = {"split": split, "intent_group": plan["intent_group"]}

    groups = task_groups(tasks, choices)
    assigned = {}
    for case_id, choice in choices.items():
        split = choice["split"]
        group = groups[case_id]
        if assigned.setdefault(group, split) != split:
            raise ValueError(f"重复组 {group} 跨开发集与留出集，涉及 {case_id}")

    index = io.StringIO()
    writer = csv.writer(index, lineterminator="\n")
    writer.writerow(("case_id", "source_snapshot", "source_type", "group_id", "selection", "reason"))
    usable = {}
    for case_id, task in sorted(tasks.items()):
        order, shipping = business_rows(task, orders, shipments)
        if order is None or not task["database"].get("user_id"):
            selection, reason = "excluded", "缺少可匹配的订单或客户引用"
        elif task.get("image_paths") or IMAGE_MARKER.search(task["conversation"]):
            selection, reason = "excluded", "参考对话包含图片材料"
        elif case_id in choices:
            selection, reason = choices[case_id]["split"], "选入按 DEMO-1 改编的用例"
            usable[case_id] = (order, shipping)
        elif groups[case_id] in assigned:
            selection, reason = "unselected", f"同组已分配至 {assigned[groups[case_id]]}"
        else:
            selection, reason = "unselected", "超过冻结配额或需另行改编为本项目范围内用例"
        writer.writerow((case_id, task["snapshot_id"], "售后" if case_id.endswith("_a") else "物流",
                         groups[case_id], selection, reason))

    if set(usable) != set(choices):
        raise ValueError(f"所选案例含已排除任务 {', '.join(sorted(set(choices) - set(usable)))}")

    files = {"scoring/index.csv": index.getvalue().encode("utf-8-sig")}
    snapshot_hashes = {}
    for split, entries in plans.items():
        cases = [runtime_case(plan, *usable[plan["case_id"]]) for plan in entries]
        files[f"inputs/{split}.json"] = json_bytes({"version": VERSION, "cases": cases})
        snapshot_hashes.update({case["case_id"]: digest(json_bytes(case["snapshot"])) for case in cases})

    fingerprints = {name: digest(contents) for name, contents in files.items()}
    fingerprints.update({f"scoring/{split}.json": digest((EVAL / "scoring" / f"{split}.json").read_bytes())
                         for split in plans})
    manifest = {
        "version": VERSION,
        "policy": POLICY,
        "split_sizes": {split: len(entries) for split, entries in plans.items()},
        "source_sha256": {name: digest((raw / name).read_bytes()) for name in SOURCE_FILES},
        "files_sha256": fingerprints,
        "snapshot_sha256": snapshot_hashes,
    }
    files["scoring/manifest.json"] = json_bytes(manifest)
    return files


def freeze(check, raw):
    files = frozen_files(raw)
    manifest_path = EVAL / "scoring" / "manifest.json"
    if check:
        for name, contents in files.items():
            path = EVAL / name
            if not path.is_file() or path.read_bytes() != contents:
                raise ValueError(f"冻结文件与预期不一致 {name}")
    else:
        if manifest_path.is_file():
            previous = load_json(manifest_path)
            if previous["version"] == VERSION and manifest_path.read_bytes() != files["scoring/manifest.json"]:
                raise ValueError(f"{VERSION} 已冻结。更改案例、来源或评分后须更新版本号")
        for name, contents in files.items():
            path = EVAL / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(contents)
    print(f"{VERSION}：8 条开发任务、12 条留出任务；案例组无跨集，快照和文件摘要一致")


def restore(split, case_id, target):
    inputs = load_json(EVAL / "inputs" / f"{split}.json")
    snapshot = next((case["snapshot"] for case in inputs["cases"] if case["case_id"] == case_id), None)
    if snapshot is None:
        raise ValueError(f"{split} 中没有任务 {case_id}")
    rows = [tuple(order[key] for key in ORDER_COLUMNS) for order in snapshot["orders"]]
    if snapshot["tickets"] or snapshot["ledger"]:
        raise ValueError("D2 的初始工单和退款账本应为空")
    with target.open("xb"):
        pass
    try:
        with closing(sqlite3.connect(target)) as db, db:
            setup(db)
            db.executemany("INSERT INTO orders VALUES (?,?,?,?,?,?,?)", rows)
    except (OSError, sqlite3.Error):
        target.unlink()
        raise
    print(f"{case_id} 已恢复到 {target}，客户 {CUSTOMER}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    freeze_parser = subparsers.add_parser("freeze")
    freeze_parser.add_argument("--check", action="store_true")
    freeze_parser.add_argument("--source", type=Path, default=RAW)
    restore_parser = subparsers.add_parser("restore")
    restore_parser.add_argument("--split", choices=SPLIT_COUNTS, required=True)
    restore_parser.add_argument("--case", required=True)
    restore_parser.add_argument("--db", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "freeze":
        freeze(args.check, args.source)
    else:
        restore(args.split, args.case, args.db)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, sqlite3.Error) as error:
        raise SystemExit(str(error))
