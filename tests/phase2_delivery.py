"""Offline shipment boundaries and restart. Uses a fresh copy per scenario."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/"src"), str(ROOT/"scripts")]
import phase1
import logistics
import shopping_goals as g
import shopping_goal_demo as demo
from shopping_goal_model import offline_completion
import run_phase1 as runner

runner.goals, runner.demo = g, demo
BUYER = "BUY-001"
LIMIT = logistics.STALL_SECONDS


def decisions(folder):
    return [json.loads(line) for line in (folder/"decisions.jsonl").read_text(encoding="utf8").splitlines()
            if '"before_state"' in line]


def exercise(folder, group, kind, delta, choice, restart=False):
    folder.mkdir(parents=True)
    dbfile = folder/"demo.sqlite"
    shutil.copyfile(ROOT/".local/phase1/core-v2.sqlite", dbfile)
    trace = phase1.Trace(folder, group, folder.name)
    with trace.turn():
        runner.replay(dbfile, "P02", None, [], trace)
    with demo.connect(dbfile) as db:
        def goal():
            return g.owned(db, BUYER)
        order = goal()["order_id"]
        origin = g.clock(db) + 3600
        def advance(seconds):
            demo.change_clock(db, g.stamp(origin+seconds))
        def event(name, typ, seconds):
            g.accept_event(db, order, name, typ, g.stamp(origin+seconds))
        def model(messages, tools, **kwargs):
            reply = offline_completion(messages, tools)
            allowed = tools[0]["function"]["parameters"]["properties"]["action"]["enum"]
            if "wait" in allowed:
                assert set(allowed)=={"wait","review_delivery"}
                ctx = json.loads(messages[-1]["content"])
                event_data = ctx["evidence"]["event"]
                if event_data["pending_review"]:
                    assert event_data["pending_task_kinds"] == ["stall"]
                    assert "pending" not in ctx
                    assert "即使 elapsed_seconds 为 0" in messages[0]["content"]
                runner.save(folder/("input-"+str(len(decisions(folder)))+".json"), ctx)
                reply["tool_calls"][0]["function"]["arguments"] = json.dumps({"action":choice})
            return reply
        def wake():
            with trace.turn():
                for job in g.scheduled(db):
                    g.plan(db, goal(), job["trigger"], model)
        advance(0)
        event("dispatch","dispatch",-600)
        if kind=="transit":
            event("picked","pickup",-300)
        event("fixture-pickup" if restart else "latest",kind,0)
        if restart:
            wake()
            runner.save(folder/"origin.json",dict(pid=os.getpid(), flags=trace.flags,
                        instant=origin, goal=goal()["id"], order=order, buyer=BUYER))
            return
        advance(LIMIT+delta)
        wake()
        row, = decisions(folder)
        actual = runner.read(folder/"input-0.json")["evidence"]["event"]
        assert actual==row["observed"] and actual["elapsed_seconds"]==LIMIT+delta
        assert actual["stall_seconds"]==LIMIT and actual["happened_at_iso"]==g.stamp(origin)
        assert row["proposed"]==choice and row["corrected"]==(delta>=0 and choice=="wait")
        assert row["action"]==("review_delivery" if delta>=0 else choice)
        assert row["compacted"]==bool(trace.flags["compact_context"])
        current = runner.state(db, BUYER)
        runner.save(folder/"threshold.json",current)
        assert current["goal_tasks"]==int(delta>=0)
        event("latest",kind,0)
        wake()
        with trace.turn():
            g.plan(db, goal(), "timer", model)
        repeated = runner.state(db,BUYER)
        runner.save(folder/"repeated.json",repeated)
        assert current==repeated and current["orders"]==17
        if delta>=0:
            assert current["tasks"]==[[1,"stall","待核查",1]]
            advance(LIMIT+60)
            event("fresh","transit",LIMIT+60)
            wake()
            last = decisions(folder)[-1]
            assert last["observed"]["elapsed_seconds"]==0 and last["observed"]["pending_review"]
            assert last["action"]=="review_delivery" and last["proposed"]==choice
            assert last["corrected"]==(choice=="wait")
            assert last["compacted"]==bool(trace.flags["compact_context"])
            assert runner.state(db,BUYER)["tasks"]==[[1,"stall","物流已恢复",1]]
            advance(LIMIT+120)
            event("end","delivered",LIMIT+120)
            wake()
            assert goal()["status"]=="closed" and decisions(folder)[-1]["action"]=="review_delivery"
        runner.save(folder/"final.json",runner.state(db,BUYER))


def resume(folder, group):
    initial=runner.read(folder/"origin.json")
    trace=phase1.Trace(folder,group,folder.name)
    path=folder/"demo.sqlite"
    with demo.connect(path) as db:
        goal=g.owned(db,initial["buyer"])
        assert (goal["id"],goal["order_id"])==(initial["goal"],initial["order"])
        assert initial["flags"]==trace.flags and initial["pid"]!=os.getpid()
        demo.change_clock(db,g.stamp(initial["instant"]+LIMIT))
        runner.observe(path,trace,db,BUYER,goal["id"])
        state=runner.state(db,BUYER)
        runner.save(folder/"restart.json",dict(pid=os.getpid(),flags=trace.flags,state=state))
        window=runner.read(folder/"state_at_deadline.json")
        assert window["offset"]<=3 and window["state"]["tasks"]==state["tasks"]==[[1,"stall","待核查",1]]
        observed=decisions(folder)[-1]["observed"]
        assert observed["elapsed_seconds"]==LIMIT
        timeline=[json.loads(line) for line in (folder/"timeline.jsonl").read_text().splitlines()]
        clock=next(e for e in timeline if e["event"]=="clock_commit")
        assert clock["event_id"]==observed["event_id"]


if __name__=="__main__":
    if not __debug__:
        raise RuntimeError("enable assertions")
    out=Path(sys.argv[1]).resolve()
    if len(sys.argv)>2:
        group=sys.argv[3]
        if sys.argv[2]=="setup":
            exercise(out,group,"pickup",0,"wait",True)
        else:
            resume(out,group)
    else:
        out.mkdir(parents=True)
        for group in phase1.GROUPS:
            for kind in ("pickup","transit"):
                for delta in (-1,0,1):
                    for choice in ("wait","review_delivery"):
                        exercise(out/group/f"{kind}_{delta}_{choice}",group,kind,delta,choice)
            for stage in ("setup","resume"):
                subprocess.run([sys.executable,"-X","utf8",__file__,out/group/"restart",stage,group],
                               check=True,timeout=20)
            print(group,"13/13",flush=True)
