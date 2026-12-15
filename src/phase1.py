"""Opt-in task-local instrumentation. No prompts, payloads or credentials on disk."""
from contextlib import contextmanager
from contextvars import ContextVar
import json
from threading import Lock, Event
from time import monotonic, time
from uuid import uuid4

KEYS = ("skip_single_action", "batch_tool_calls", "compact_context", "event_driven")
GROUPS = {name: dict(zip(KEYS, map(int, bits))) for name, bits in
          zip("ABCDEF", ("0000", "1000", "0100", "0010", "0001", "1111"))}
_current = ContextVar("phase1_scope", default=None)
_decision = ContextVar("phase1_decision", default=None)
_request = ContextVar("phase1_request", default=None)


def request_id():
    return _request.get()


class Trace:
    def __init__(self, folder, group, task, *, simulated=True):
        self.flags = GROUPS[group].copy()
        self.folder, self.task, self.simulated = folder, task, simulated
        self.lock = Lock()
        self.finished = Event()
        for name in ("calls", "decisions", "timeline"):
            (folder / (name + ".jsonl")).touch()

    def write(self, stream, **fields):
        with self.lock:
            row = dict(task=self.task, mono=monotonic(), **fields)
            with (self.folder / (stream + ".jsonl")).open("a", encoding="utf8") as out:
                print(json.dumps(row, ensure_ascii=False), file=out)

    @contextmanager
    def turn(self):
        token = _current.set((self, uuid4().hex))
        decision = _decision.set(None)
        try:
            yield
        finally:
            _decision.reset(decision)
            _current.reset(token)


def committed(receipt, action, evidence):
    if _current.get() and action == "review_delivery":
        _current.get()[0].write("timeline", event="committed", receipt=receipt, evidence=evidence)


def activity(row):
    if _current.get():
        trace, turn = _current.get()
        trace.write("decisions", decision=uuid4().hex, turn=turn, purpose="business",
                    source="confirmation" if row["action"]=="purchase_confirmed" else "rule",
                    action=row["action"], trigger=row["trigger"], version=row["version"],
                    receipt=row["id"], evidence=json.loads(row["evidence"]), attempts=0, changed=True)


def enabled(key):
    return bool(_current.get() and _current.get()[0].flags[key])


def start(purpose, **fields):
    if _current.get():
        trace, turn = _current.get()
        _decision.set(dict(turn=turn, decision=uuid4().hex, purpose=purpose, attempts=0, **fields))


def finish(**fields):
    row = _decision.get()
    if row:
        _current.get()[0].write("decisions", **row, **fields)
        _decision.set(None)


@contextmanager
def attempt(model, messages, tools, native=False):
    row = _decision.get()
    data = {}
    if not row:
        yield data
        return
    trace, _ = _current.get()
    row["attempts"] += 1
    rid = uuid4().hex
    token = _request.set(rid)
    started = monotonic()
    record = dict(request=rid, decision=row["decision"], turn=row["turn"], purpose=row["purpose"],
                  model=model, retry=row["attempts"]-1, started=time(), status="ok", error=None,
                  source="mock" if trace.simulated else "native" if native else "external",
                  context_bytes=len(json.dumps([messages, tools], ensure_ascii=False).encode()))
    try:
        yield data
    except Exception as error:
        record.update(status="error", error=type(error).__name__)
        raise
    finally:
        _request.reset(token)
        usage = data.get("usage") or {}
        if not isinstance(usage, dict):
            usage = {}
        trace.write("calls", **record, ended=time(), duration=monotonic()-started,
                    input_tokens=usage.get("prompt_tokens"), output_tokens=usage.get("completion_tokens"),
                    cached_tokens=usage.get("prompt_cache_hit_tokens"),
                    cost_source="unknown" if trace.simulated else "provider" if native else "external")


def invoke(client, messages, tools, **kwargs):
    if not _decision.get() or getattr(client, "_per_attempt", False) is True:
        return client(messages, tools, **kwargs)
    with attempt("offline" if _current.get()[0].simulated else "external", messages, tools) as data:
        result = client(messages, tools, **kwargs)
        if isinstance(result, dict):
            data["usage"] = result.get("usage")
        return result


def compact(context, goal, pending):
    facts = context["evidence"]
    result = {k:v for k,v in context.items() if k != "evidence" and v is not None}
    result.update(scope="self", confirmed=bool(goal["order_id"]))
    if goal["status"] != "watching":
        result["pending"] = pending
    evidence = result["evidence"] = {}
    for key, fields in (("catalogue", ("sku","price_cents","stock","ml","grams")),
                        ("preferences", ("id","scope","preference","effective_at"))):
        if key in facts:
            evidence[key] = [{k:item[k] for k in fields} for item in facts[key]]
    if "quotes" in facts:
        evidence["quotes"] = {sku:{k:q[k] for k in ("id","carrier","arrives_at","dispatch_hours","updated_at")
                                   if q.get(k) is not None} for sku,q in facts["quotes"].items()}
    for key in ("event", "history"):
        if key in facts:
            evidence[key] = facts[key]
    return result


def proposal_issue(error):
    from shopping_goal_model import ISSUES
    code = getattr(error, "proposal_issue", None)
    return code if isinstance(code, str) and code in ISSUES else None


def select(complete, context, actions, goal, pending=False):
    from shopping_goal_model import choose
    direct = enabled("skip_single_action") and len(actions) == 1 and (
        actions[0] in ("read_preferences", "read_catalogue", "read_delivery", "read_history")
        or (actions == ("ask",) and context["missing"] and
            (goal["budget"] is None or goal["deadline"] is None)))
    sizes = {}
    if not direct and enabled("compact_context"):
        smaller = compact(context, goal, pending)
        sizes = dict(before=len(json.dumps(context, ensure_ascii=False).encode()),
                     after=len(json.dumps(smaller, ensure_ascii=False).encode()))
        if sizes["after"] < sizes["before"]:
            context = smaller
        else:
            sizes = {}
    start("goal", **sizes, compacted=bool(sizes), trigger=context["trigger"], version=goal["version"], allowed=actions,
          source="rule" if direct else "mock" if _current.get() and _current.get()[0].simulated else "model",
          skip="single" if direct else None)
    try:
        return actions[0] if direct else choose(complete, context, actions)
    except Exception as error:
        finish(error=type(error).__name__, issue=proposal_issue(error), action=None)
        raise
