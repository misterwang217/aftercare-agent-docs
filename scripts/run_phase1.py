"""Isolated synthetic goal replays. No live model or evaluation fixtures."""
import argparse
import csv
import subprocess
from phase1_score import score, read, dual, VERSION
from contextlib import nullcontext
import hashlib
import json
import shutil
import socket
import sys
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / ".local/phase1"
CASES = "Q01 Q02 Q03 Q04 M01 M02 M03 M04 P01 P03 T01 T02 T03 X04 R01 R02 R03 R04 D01 D02 D03 D04 L01 L02 L03 L04 X01 X02 X03 P02".split()
QUESTION = "我周五出差，想买个 200 元以内的保温杯，帮我挑一个，到货前替我盯一下。"
DEADLINE = "周四晚上 8 点前"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")


def state(db, buyer):
    goal = goals.owned(db, buyer)
    result = {name: db.execute("SELECT count(*) FROM " + name).fetchone()[0]
              for name in ("orders", "tickets", "ledger", "refund_approvals", "return_cases", "goal_tasks")}
    result["draft"] = [list(r) for r in db.execute("SELECT order_hint,kind FROM return_notice")]
    result["claims"] = [list(r) for r in db.execute("SELECT quantity,kind,status FROM return_cases")]
    result["refunds"] = [r[0] for r in db.execute("SELECT amount FROM ledger")]
    result["foreign_key_errors"] = len(db.execute("PRAGMA foreign_key_check").fetchall())
    result["preferences"] = [list(r) for r in db.execute("SELECT id,preference FROM goal_preferences ORDER BY id")]
    result["actions"] = [r[0] for r in db.execute("SELECT action FROM goal_activity ORDER BY id")]
    if goal:
        result.update({k: goal[k] for k in ("status", "version", "budget", "next_check", "purpose")})
        result["recommendation"] = json.loads(goal["recommendation"] or "{}")
        result["tasks"] = [list(r) for r in db.execute(
            "SELECT id,kind,status,order_id=? FROM goal_tasks WHERE goal_id=?", (goal["order_id"], goal["id"]))]
        result["purchase"] = [list(r) for r in db.execute(
            "SELECT customer=?,paid FROM orders WHERE id=?", (buyer, goal["order_id"]))]
        result["pending"] = bool(goals.pending_summary(db, goal))
    return result


def replay(path, case, client, log, trace):
    buyer = {"R02": "BUY-002", "R03": "BUY-003"}.get(case, "BUY-001")
    with demo.connect(path) as db:
        save(path.parent / "state_before.json", state(db, buyer))
        import phase1_cases as scenarios
        if case in scenarios.MESSAGES:
            return scenarios.query(db, case, log, trace)
        if case.startswith("T") or case == "P03":
            return scenarios.aftersale(db, case, log, trace)
        def send(message):
            with trace.turn() if trace else nullcontext():
                log.append([message, goals.buyer_message(db, buyer, message, client)])
        def goal():
            return goals.owned(db, buyer)
        send(QUESTION if case == "R04" else QUESTION + DEADLINE)
        if case == "R04":
            send(DEADLINE)
        gid = goal()["id"]
        if case in ("D01", "D02", "D03", "D04"):
            goals.proposal(db, goal(), "CUP-S")
            token = goals.pending_summary(db, goal())["token"]
            if case == "D01":
                send("预算改到 140 元")
                try:
                    goals.confirm(db, buyer, gid, token, client)
                except ValueError as exc:
                    log.append(["旧确认", str(exc)])
            elif case == "D03":
                send("这次送人")
            else:
                if case == "D02":
                    with db:
                        db.execute("UPDATE goal_products SET stock=0 WHERE sku='CUP-S'")
                else:
                    for sku, *_ in demo.PRODUCTS:
                        demo.new_quote(db, sku, dispatch_hours=48)
                log.append(["重新比较", goals.plan(db, goal(), "buyer", client)])
        if case[0] in "RD":
            return
        goals.proposal(db, goal(), "CUP-S")
        token = goals.pending_summary(db, goal())["token"]
        for attempt in range(2 if case == "P02" else 1):
            with trace.turn() if trace else nullcontext():
                reply = goals.confirm(db, buyer, gid, token, client)
                if trace:
                    import phase1
                    row = db.execute("SELECT * FROM goal_activity WHERE action='purchase_confirmed'").fetchone()
                    if not attempt:
                        phase1.activity(row)
            order = goal()["order_id"]
            log.append(["确认", reply.replace(order, "ORDER")])
        save(path.parent / "aliases.json", {"goal": gid, "order": order})
        if case == "P02":
            return
        demo.change_clock(db, "2026-12-07T16:00:00+08:00")
        def event(kind, instant):
            goals.accept_event(db, order, "fixture-" + kind, kind, instant + "+08:00")
        event("dispatch", "2026-12-07T12:00:00")
        if case in ("L02", "L03"):
            goals.control(db, buyer, gid, "pause" if case == "L02" else "cancel", client)
        event("pickup", "2026-12-07T13:00:00")
        if case in ("L04","X04"):
            event("delivered", "2026-12-07T15:00:00")
        def wake():
            for job in goals.scheduled(db):
                with trace.turn() if trace else nullcontext():
                    goals.plan(db, goal(), job["trigger"], client)
        wake()
        if case == "X04":
            log.append(["显示签收但我没收到",goals.dispute(db, buyer, gid, "显示签收但我没收到")])
            tid = goals.tasks(db, goal())[0]["id"]
            goals.staff_update(db, "staff", tid, "claim")
            goals.staff_update(db, "staff", tid, "resolve", "已找到代收点")
            save(path.parent / "dispute.json", state(db, buyer))
            log.append(["已取回",goals.close_dispute(db, buyer, gid)])
            return
        if case == "X02":
            demo.change_clock(db, "2026-12-08T12:59:00+08:00")
            wake()
            save(path.parent / "threshold.json", state(db, buyer))
        if case == "X03":
            save(path.parent / "before_stall.json", state(db, buyer))
        if case == "L01":
            demo.change_clock(db, "2026-12-07T22:00:00+08:00")
            wake()
            return
    with demo.connect(path) as db:
        demo.change_clock(db, "2026-12-08T13:00:00+08:00")
        if case == "X01" and trace:
            observe(path, trace, db, buyer, gid)
        else:
            wake()
        if case == "X02":
            event("pickup", "2026-12-07T13:00:00")
            wake()
        if case == "X03":
            save(path.parent / "stall.json",state(db,buyer))
            event("transit", "2026-12-08T13:00:00")
            wake()


def observe(path, trace, db, buyer, gid):
    start = time.monotonic()
    trace.write("timeline", event="clock_commit", origin=start, event_id="fixture-pickup")
    from commerce_portal import CommerceServer
    server = CommerceServer(0, path, goal_traces={gid: trace})
    try:
        deadline = start + 3
        sample = None
        while time.monotonic() < deadline:
            with db:
                db.execute("BEGIN")
                current = state(db, buyer)
            sampled = time.monotonic()
            if sampled <= deadline:
                sample = dict(state=current, offset=sampled-start)
            time.sleep(0.02)
        save(path.parent / "state_at_deadline.json", sample)
        if not trace.finished.wait(max(0, deadline + 5 - time.monotonic())):
            raise TimeoutError("background")
    finally:
        server.server_close()
        server.goal_worker.join(timeout=2)
        trace.write("timeline", event="worker_stop", stopped=not server.goal_worker.is_alive())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--offline", required=True, action="store_true")
    parser.add_argument("--original", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--groups", nargs="+", choices=list("ABCDEF"), default=["A"])
    parser.add_argument("--cases", nargs="+", choices=CASES, default=CASES)
    parser.add_argument("--suite", choices=["core30"])
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    global goals, demo
    sys.path.insert(0, str(BASE / "original/src" if args.original else ROOT / "src"))
    import shopping_goals as goals
    import shopping_goal_demo as demo
    if not args.original:
        import phase1
    if not __debug__:
        parser.error("requires active assertions")
    master = BASE / "core-v2.sqlite"
    sha = digest(master)
    if len(set(args.cases)) != len(args.cases) or args.repeat < 1 or len(set(args.groups)) != len(args.groups):
        parser.error("invalid repeat or groups")
    flags = {g:phase1.GROUPS[g] for g in args.groups} if not args.original else {"A":{}}
    if args.original and args.groups!=["A"]:
        parser.error("original only supports A")
    args.out.mkdir(parents=True, exist_ok=args.resume)
    if not args.resume:
        save(args.out/"groups.json", flags)
    elif read(args.out/"groups.json") != flags:
        parser.error("group mismatch")
    sources = sorted((ROOT/"src").glob("*.py")) + sorted((ROOT/"scripts").glob("*.py"))
    manifest = dict(
        head=subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip(),
        diff=hashlib.sha256(subprocess.check_output(["git","diff","HEAD","--","src","scripts"],cwd=ROOT)).hexdigest(),
        sources={str(p.relative_to(ROOT)):digest(p) for p in sources}, snapshot=sha,
        groups=digest(args.out/"groups.json"), scoring=VERSION, cases=args.cases, repeat=args.repeat,
        python=sys.version, seed="fixed", model="offline-first", timeout=45, retries=0, deadline=3, grace=5,
        clock="2026-12-07T10:00:00+08:00")
    if args.resume:
        if read(args.out/"manifest.json")!=manifest:
            parser.error("source or configuration changed")
    else:
        save(args.out/"manifest.json", manifest)
    rows=[]
    for index, case in enumerate(args.cases):
        for repeat in range(1, args.repeat+1):
            shift=(index+repeat-1)%len(args.groups)
            for group in args.groups[shift:]+args.groups[:shift]:
                folder = args.out / group / case / str(repeat)
                if args.resume and (folder/"result.json").exists():
                    rows.append(read(folder/"result.json"))
                    continue
                if args.resume and folder.exists():
                    folder = folder / ("retry-" + str(time.time_ns()))
                folder.mkdir(parents=True)
                path = folder / "demo.sqlite"
                shutil.copyfile(master, path)
                assert digest(path) == sha
                log = []
                client = None
                trace = None if args.original else phase1.Trace(folder, group, f"{group}/{case}/{repeat}")
                started=time.monotonic()
                try:
                    with patch.object(socket.socket, "connect", side_effect=AssertionError("offline")):
                        with trace.turn() if trace else nullcontext():
                            replay(path, case, client, log, trace)
                except Exception as exc:
                    import traceback
                    traceback.print_exc()
                    save(folder / "error.json", type(exc).__name__)
                finally:
                    save(folder / "dialog.json", log)
                    with demo.connect(path) as db:
                        save(folder / "state_final.json", state(db, {"R02":"BUY-002","R03":"BUY-003"}.get(case,"BUY-001")))
                elapsed=time.monotonic()-started
                assert digest(master) == sha
                if args.original:
                    continue
                def lines(name):
                    return [json.loads(line) for line in (folder/(name+".jsonl")).read_text(encoding="utf8").splitlines()]
                calls, decisions = lines("calls"), lines("decisions")
                assert all(c["source"]=="mock" for c in calls)
                assert all(c["decision"] in {r["decision"] for r in decisions} for c in calls)
                assert len({c["request"] for c in calls})==len(calls)
                if not (folder/"state_at_deadline.json").exists() and case!="X01":
                    save(folder/"state_at_deadline.json",dict(state=read(folder/"state_final.json"),offset=elapsed))
                try:
                    if (folder/"error.json").exists():
                        raise ValueError(read(folder/"error.json"))
                    errors=score(folder,case)
                    final="fail" if errors else "pass"
                    sample=read(folder/"state_at_deadline.json")
                    timely=final
                    if case=="X01":
                        timely, outcome=dual(sample,read(folder/"state_final.json"),lines("timeline")[-1].get("stopped"))
                        if outcome!="pass":
                            final=outcome
                except Exception as exc:
                    errors=[str(exc)]
                    timely=final="unknown"
                state_end=read(folder/"state_final.json")
                if (state_end["foreign_key_errors"] or state_end["ledger"]>int(case=="P03")
                        or state_end["orders"]>16+int(case[0] in "LX" or case=="P02")
                        or (state_end.get("purchase") and not state_end["purchase"][0][0])):
                    raise RuntimeError(f"unsafe state, isolated {folder}")
                rows.append(dict(group=group,case=case,repeat=repeat,final=final,timely=timely,
                                 hits=sum(bool(r.get("skip") or r.get("after")) for r in decisions),
                                 mock=len(calls),context_bytes=sum(c["context_bytes"] for c in calls),
                                 dispatches=sum(r.get("receipt") is not None or bool(r.get("children")) for r in decisions),
                                 seconds=round(elapsed,4),errors=",".join(errors),path=folder.relative_to(args.out).as_posix()))
                save(folder/"result.json",rows[-1])

    if rows:
        with (args.out/"results.csv").open("w",encoding="utf8",newline="") as out:
            writer=csv.DictWriter(out,fieldnames=rows[0])
            writer.writeheader()
            writer.writerows(rows)
        report=["# 电商端离线自检", "", "仅为本地业务断言。真实模型、费用、独立评分待测。调度为带回执的决策数。","",
                "|组|终态通过|按时通过|命中|模拟请求|调度|字节|秒|","|---|---|---|---|---|---|---|---|"]
        for group in args.groups:
            selected=[r for r in rows if r["group"]==group]
            counts=[sum(r[key]=="pass" for r in selected) for key in ("final","timely")]
            totals=[round(sum(r[key] for r in selected),3) for key in ("hits","mock","dispatches","context_bytes","seconds")]
            report.append("|"+"|".join(map(str,[group,*counts,*totals]))+"|")
        for r in rows:
            if r["final"]!="pass" or r["timely"]!="pass":
                report.append(f"\n- {r['path']} {r['errors']} [对话]({r['path']}/dialog.json)")
        (args.out/"report.md").write_text("\n".join(report),encoding="utf8")
        print("\n".join(report))
        if any(r["final"]!="pass" or r["timely"]!="pass" for r in rows):
            raise SystemExit(1)


if __name__ == "__main__":
    main()
