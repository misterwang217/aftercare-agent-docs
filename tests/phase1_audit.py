"""Post-run cross-checks for the phase-one synthetic local run."""
import json
from pathlib import Path
from statistics import median, mean

base = Path(__file__).resolve().parents[1] / ".local/phase1"


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def compare(a, b, original=False):
    left, right = (read(d/"state_final.json") for d in (a, b))
    if original:
        for field in ("preferences","foreign_key_errors"):
            left.pop(field)
    actions = left.pop("actions") != right.pop("actions")
    return [name for name, changed in (("actions",actions),("state",left!=right),
            ("dialog", read(a/"dialog.json")!=read(b/"dialog.json"))) if changed]


def audit():
    report = {}
    run = base/"verified"
    cases = read(run/"manifest.json")["cases"]
    assert len(set(cases)) == 30
    for group in ["original", "A","B","C","D","E","F","rollback"]:
        diffs, elapsed = {}, []
        for case in cases:
            a = run/"A"/case/"1"
            b = (base/"frozen30/A" if group=="original" else base/"rollback/A" if group=="rollback"
                 else run/group)/case/"1"
            changed = compare(a,b,group=="original")
            if changed:
                diffs[case]=changed
            if group=="original":
                continue
            result = read(b/"result.json")
            elapsed.append(result["seconds"])
            assert result["timely"]==result["final"]=="pass"
            if case=="X01":
                events=[json.loads(line) for line in (b/"timeline.jsonl").read_text(encoding="utf8").splitlines()]
                start=next(r["origin"] for r in events if r["event"]=="clock_commit")
                assert events[-1]["stopped"]
                wake=next(r["mono"] for r in events if r["event"]=="wake" and r["trigger"]=="timer")
                delay=next(r["mono"]-start for r in events if r["event"]=="committed" and r["mono"]>=wake)
                assert delay<=3
        report[group]={"differences":diffs}
        if elapsed:
            report[group].update(mean=mean(elapsed),median=median(elapsed),commit_seconds=round(delay,4))
    print(json.dumps(report,indent=2))
    (run/"comparison.json").write_text(json.dumps(report,indent=2), encoding="utf8")
    assert set(report["original"]["differences"])=={"T02","M01"}
    for group in ("A","B","C","D","rollback"):
        assert not report[group]["differences"]
    for group in ("E","F"):
        assert report[group]["differences"]=={"L01":["actions"],"X02":["actions"]}


if __name__=="__main__":
    audit()
