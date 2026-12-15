"""Persistent shopping and delivery goals for the independent cup demonstration."""

import json
import re
import secrets
from datetime import datetime, timedelta
from pathlib import Path

import logistics
import return_service as returns
from aftercare import PENDING_REVIEW, payable_amount
from partial_returns import REJECTED, WITHDRAWN, begin_write
import phase1


START = "2026-12-07T10:00:00+08:00"
ACTIVE = ("planning", "watching", "dispute", "paused")
LABELS = {"planning": "选购中", "watching": "配送跟进中", "dispute": "签收核查中",
          "paused": "已暂停", "cancelled": "已停止", "closed": "已结案"}
SHOP = "云栈模拟店"
AUTO_TRIGGER = ("timer", "logistics")
PRICE = re.compile(r"(?:预算[^\d]{0,5}|[¥￥])\s*(\d{1,6})|(\d{1,6})\s*(?:块|元)")
START_GOAL = re.compile(r"保温杯.*(?:买|挑|选|推荐|盯|跟进|出差)|(?:买|挑|选|推荐|出差).*保温杯")
PURCHASE = re.compile(r"(?:就|要|买|选|下单).*(CUP-[SLM]|首选)|^CUP-[SLM]$", re.I)
CORRECTION = re.compile(r"(?:我自己|我本人|我平时).{0,18}(?:大杯|大容量|轻便|轻一点)")
ORDER_CANCEL = re.compile(r"(?:取消|撤销)(?:这笔|这份|我的|本笔|本)?(?:模拟)?(?:订单|购买)|取消.*(?:CUP-ORD-|ORD-)", re.I)
ORDER_NUMBER = re.compile(r"(?:CUP-ORD-|ORD-)[a-z0-9]+", re.I)
CHINESE_HOURS = {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6,
                 "七": 7, "八": 8, "九": 9, "十": 10, "十一": 11, "十二": 12}


def eligible(db, customer):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='goal_buyers'").fetchone()
                and db.execute("SELECT 1 FROM goal_buyers WHERE customer=?", (customer,)).fetchone())


def install(db):
    db.executescript(Path(__file__).with_name("shopping_goals.sql").read_text(encoding="utf-8"))


def clock(db):
    return db.execute("SELECT instant FROM goal_clock WHERE id=1").fetchone()["instant"]


def stamp(value):
    return datetime.fromtimestamp(value, logistics.LOCAL_TIME).isoformat() if value is not None else None


def record(db, goal, trigger, action, reason, evidence=(), receipt=None):
    event = {"trigger": trigger, "action": action, "reason": reason, "evidence": list(evidence), "receipt": receipt}
    db.execute("""INSERT INTO goal_activity(goal_id,version,trigger,action,reason,evidence,receipt,happened_at)
                  VALUES (?,?,?,?,?,?,?,?)""",
               (goal["id"], goal["version"], trigger, action, reason, json.dumps(event["evidence"], ensure_ascii=False),
                json.dumps(receipt, ensure_ascii=False), clock(db)))
    return event


def owned(db, customer, goal_id=None):
    if goal_id is not None:
        return db.execute("SELECT * FROM shopping_goals WHERE customer=? AND id=?", (customer, goal_id)).fetchone()
    return db.execute("""SELECT * FROM shopping_goals WHERE customer=? ORDER BY
                         (status IN ('planning','watching','dispute','paused')) DESC, rowid DESC LIMIT 1""",
                      (customer,)).fetchone()


def require_goal(db, customer, goal_id):
    goal = owned(db, customer, goal_id)
    if goal is None:
        raise ValueError("找不到当前买家的购物目标。")
    return goal


def preferences(db, goal):
    if goal["purpose"] != "self":
        return []
    row = db.execute("""SELECT id, preference, scope, quote, effective_at FROM goal_preferences
                       WHERE customer=? AND effective_at<=? ORDER BY effective_at DESC,id DESC LIMIT 1""",
                     (goal["customer"], clock(db))).fetchone()
    return [dict(row)] if row else []


def shipment_evidence(db, goal):
    event = logistics._latest(db, goal["order_id"])
    return dict(event) if event else None


def options(db):
    return [dict(row) for row in db.execute("SELECT * FROM goal_products ORDER BY price_cents,sku")]


def quote_options(db):
    return {row["sku"]: dict(row) for row in db.execute("""
        SELECT q.* FROM goal_quotes q WHERE q.id=(
            SELECT id FROM goal_quotes WHERE sku=q.sku AND updated_at<=?
            ORDER BY updated_at DESC,id DESC LIMIT 1)
        """, (clock(db),))}


def rank(goal, catalogue, quotes, prefs, now):
    products = [dict(item) for item in catalogue if item["stock"] and item["price_cents"] <= goal["budget"]]
    feasible, unknown = [], []
    for item in products:
        quote = quotes.get(item["sku"]) or {}
        item["quote"] = quote
        arrival = quote.get("arrives_at")
        if arrival is None or arrival < now:
            if arrival is not None:
                item["quote"] = {**quote, "arrives_at": None}
            unknown.append(item)
        elif arrival <= goal["deadline"]:
            feasible.append(item)
    if goal["accepts_unknown"]:
        feasible.extend(unknown)
    ordering = {"light": lambda item: item["grams"], "large": lambda item: -item["ml"]}
    if prefs:
        feasible.sort(key=lambda item: (item["quote"].get("arrives_at") is None,
                                        ordering[prefs[0]["preference"]](item), item["price_cents"]))
    return feasible, unknown


def money(cents):
    return f"¥{cents / 100:.2f}"


def time_text(value):
    return datetime.fromtimestamp(value, logistics.LOCAL_TIME).strftime("%m月%d日 %H:%M")


def describe(item):
    quote = item["quote"]
    arrival = quote.get("arrives_at")
    eta = f"{quote['carrier']}预计 {time_text(arrival)} 送达" if arrival is not None else "到货时间未知"
    if arrival is None and quote.get("dispatch_hours") is not None:
        eta += f"（{quote['dispatch_hours']} 小时内发货）"
    evidence_time = f"，更新于 {time_text(quote['updated_at'])}" if quote else ""
    return (f"{item['title']}（{item['sku']}），到手 {money(item['price_cents'])}，"
            f"{item['ml']} mL，空杯 {item['grams']} g，{eta}{evidence_time}。")


def catalogue_with_titles(db):
    titles = {row["product_id"]: row["title"] for row in db.execute(
        "SELECT product_id,title FROM portal_policies WHERE product_id IN (SELECT sku FROM goal_products)")}
    return [{**item, "title": titles[item["sku"]]} for item in options(db)]


def verified_history(db, goal):
    row = db.execute("""SELECT o.id,p.ml,p.grams FROM orders o JOIN portal_orders d ON d.order_id=o.id
                        JOIN goal_products p ON p.sku=d.product_id JOIN order_lines l ON l.order_id=o.id AND l.line_id=p.sku
                        WHERE o.customer=? AND o.status='已签收' AND d.ordered_at<=?
                        ORDER BY d.ordered_at DESC LIMIT 1""", (goal["customer"], stamp(clock(db)))).fetchone()
    return dict(row) if row else None


def recommendation(goal, facts, now, old_quote=None):
    prefs, quotes, catalogue = facts.get("preferences", []), facts["quotes"], facts["catalogue"]
    feasible, unknown = rank(goal, catalogue, quotes, prefs, now)
    text = ""
    if old_quote and old_quote["sku"] not in [item["sku"] for item in feasible]:
        sku = old_quote["sku"]
        product = next(item for item in catalogue if item["sku"] == sku)
        latest = quotes.get(sku)
        reason = ("已缺货" if product["stock"] == 0 else "超出当前预算" if product["price_cents"] > goal["budget"]
                  else f"最新预计 {time_text(latest['arrives_at'])} 送达，晚于期限"
                  if latest and latest.get("arrives_at") else "当前到货时间无法核实")
        text = f"原选 {sku} {reason}，已重查其余候选。可以换款、延长收货期限或停止本次目标。\n"
    if not feasible:
        if unknown:
            return {"skus": [], "evidence": [item["quote"].get("id") for item in unknown],
                    "text": text + "目前只有发货信息，无法确认能在期限前到货。"
                    + " ".join(describe(item) for item in unknown)
                    + "\n您愿意接受到货时间未知，还是先等等？"}
        return {"skus": [], "evidence": [], "text": text + "目前没有同时满足预算、库存和收货期限的杯子。您愿意调整哪一项？"}
    if prefs:
        preference = prefs[0]
        text += f"本次按您说的「{preference['quote']}」比较（偏好证据 #{preference['id']}）。\n"
    elif goal["purpose"] == "gift":
        text += "这次是送人，先按到手价比较。收礼人更在意轻便还是容量？\n"
    else:
        text += "目前没有适用的偏好记录，先按到手价比较。\n"
        history = facts.get("history")
        if history:
            text += f"可参考自己已购的 {history['ml']} mL 规格。您这次还希望接近这个容量吗？\n"
    text += "首选 " + describe(feasible[0])
    if len(feasible) > 1:
        text += "\n备选 " + describe(feasible[1])
    return {"skus": [item["sku"] for item in feasible], "text": text,
            "evidence": [f"quote:{item['quote']['id']}" for item in feasible if item["quote"]]
                        + [f"preference:{item['id']}" for item in prefs]
                        + ([f"history:{facts['history']['id']}"] if facts.get("history") else [])}


def deadline_value(message, now):
    match = re.search(r"(?:周|星期)([一二三四五六日天])\s*(上午|早上|中午|下午|晚上)?\s*([\d一二两三四五六七八九十]{1,2})\s*点", message)
    if match:
        day, period, hour = match.groups()
        hour = int(hour) if hour.isdecimal() else CHINESE_HOURS.get(hour, 0)
        if period in ("下午", "晚上") and 0 < hour < 12:
            hour += 12
        instant = datetime.fromtimestamp(now, logistics.LOCAL_TIME)
        offset = ("一二三四五六日".index(day.replace("天", "日")) - instant.weekday()) % 7
        result = (instant + timedelta(days=offset)).replace(hour=hour, minute=0, second=0, microsecond=0)
        if result.timestamp() <= now:
            result += timedelta(days=7)
        return int(result.timestamp())
    match = re.search(r"20\d\d-\d\d-\d\d[ T]\d\d:\d\d", message)
    if match:
        return int(datetime.fromisoformat(match[0]).replace(tzinfo=logistics.LOCAL_TIME).timestamp())
    return None


def edit(db, goal, message):
    updates = {}
    price = PRICE.search(message)
    if price:
        updates.update(budget=int(price[1] or price[2]) * 100, budget_source=message)
    deadline = deadline_value(message, clock(db))
    if deadline is not None:
        if deadline <= clock(db):
            raise ValueError("最晚收货时间必须晚于当前模拟时间。")
        updates.update(deadline=deadline, deadline_source=message)
    if re.search(r"这次送人|送给|送人|给别人", message) and not CORRECTION.search(message):
        updates["purpose"] = "gift"
    if re.search(r"这次自用|给自己|这次自己用", message):
        updates["purpose"] = "self"
    if re.search(r"(?:可以|愿意|我)接受.*(?:未知|不确定)|接受到货时间未知", message):
        updates["accepts_unknown"] = 1
    if re.search(r"替我盯|帮我盯|帮我跟进|替我跟进", message):
        updates["follow"] = 1
    if goal["order_id"] and updates:
        return goal
    if updates:
        db.execute(f"""UPDATE shopping_goals SET {', '.join(key + '=?' for key in updates)},
                       version=version+1,updated_at=? WHERE id=?""",
                   (*updates.values(), clock(db), goal["id"]))
    return require_goal(db, goal["customer"], goal["id"])


def proposal(db, goal, sku):
    with db:
        begin_write(db)
        goal = require_goal(db, goal["customer"], goal["id"])
        result = json.loads(goal["recommendation"] or "{}")
        if goal["status"] != "planning" or sku not in result.get("skus", []):
            raise ValueError("请先从当前符合条件的推荐里选择商品。")
        feasible, _ = rank(goal, options(db), quote_options(db), preferences(db, goal), clock(db))
        item = next((p for p in feasible if p["sku"] == sku), None)
        if item is None:
            result = recommendation(goal, {"catalogue": catalogue_with_titles(db), "quotes": quote_options(db),
                                            "preferences": preferences(db, goal)}, clock(db), {"sku": sku})
            db.execute("UPDATE shopping_goals SET recommendation=?,version=version+1 WHERE id=?",
                       (json.dumps(result, ensure_ascii=False), goal["id"]))
            record(db, goal, "buyer", "purchase_changed", "选款时发现商品或配送变化",
                   result["evidence"], {"orders_written": 0})
            return result["text"]
        db.execute("UPDATE shopping_goals SET version=version+1,updated_at=? WHERE id=?", (clock(db), goal["id"]))
        goal = require_goal(db, goal["customer"], goal["id"])
        db.execute("INSERT INTO goal_confirmations VALUES (?,?,?,?,?,1,?,?,NULL)",
                   (secrets.token_urlsafe(24), goal["id"], goal["version"], item["shop"], sku, item["price_cents"],
                    item["quote"].get("id")))
        record(db, goal, "buyer", "purchase_summary", "等买家确认模拟购买",
               result.get("evidence", []), {"sku": sku, "total_cents": item["price_cents"], "quantity": 1})
    return "已准备模拟购买摘要。请核对店铺、商品、数量和总价，再确认购买。"


def pending_summary(db, goal):
    return db.execute("SELECT * FROM goal_confirmations WHERE goal_id=? AND version=? AND order_id IS NULL",
                      (goal["id"], goal["version"])).fetchone()


def tasks(db, goal, *, internal=False):
    rows = db.execute("SELECT * FROM goal_tasks WHERE goal_id=? ORDER BY id", (goal["id"],))
    fields = ("id", "kind", "status", "resolution", "updated_at")
    return [dict(row) if internal else {key: row[key] for key in fields} for row in rows]


def view(db, customer, goal_id=None):
    goal = owned(db, customer, goal_id)
    if not goal:
        return None
    summary = pending_summary(db, goal)
    order_id = goal["order_id"]
    cancellation = cancellation_view(db, order_id) if order_id else None
    shipment = logistics.view(db, order_id) if order_id else None
    pref = preferences(db, goal)
    events = db.execute("""SELECT trigger,action,reason,evidence,receipt,happened_at FROM goal_activity
                          WHERE goal_id=? ORDER BY id DESC LIMIT 24""", (goal["id"],))
    return {**{k: goal[k] for k in ("id", "version", "purpose", "status", "budget", "order_id", "stop_reason")},
            "label": LABELS[goal["status"]], "deadline": stamp(goal["deadline"]), "next_check": stamp(goal["next_check"]),
            "recommendation": json.loads(goal["recommendation"] or "null"),
            "preferences": [{"id": item["id"], "quote": item["quote"], "scope": item["scope"],
                             "effective_at": stamp(item["effective_at"])} for item in pref],
            "confirmation": dict(summary) if summary else None,
            "shipment": shipment,
            "order_cancellation": cancellation,
            "can_cancel_order": bool(shipment and shipment["status"] == "已付款"),
            "tasks": tasks(db, goal), "activity": [{**dict(event), "evidence": json.loads(event["evidence"]),
                "receipt": json.loads(event["receipt"]), "happened_at": stamp(event["happened_at"])} for event in events]}


def scheduled(db):
    now = clock(db)
    return db.execute("""SELECT customer,id,COALESCE(wake_source,'timer') AS trigger FROM shopping_goals
                         WHERE status='watching' AND next_check<=? ORDER BY next_check,id""", (now,)).fetchall()


def due_at(event, now):
    stalled_at = event["happened_at"] + logistics.STALL_SECONDS if event and event["kind"] in ("pickup", "transit") else 0
    return min(stalled_at, now + 6 * 3600) if stalled_at > now else now + 6 * 3600


def delivery_state(db, goal):
    return dict(status=goal["status"], next_check=goal["next_check"],
                tasks=[(t["id"], t["kind"], t["status"]) for t in tasks(db, goal)])


def review_delivery(db, goal, trigger, event):
    now = clock(db)
    order = goal["order_id"]
    stalled = (event and event["kind"] in ("pickup", "transit") and event["happened_at"] <= now - logistics.STALL_SECONDS)
    if stalled:
        db.execute("""INSERT INTO goal_tasks(goal_id,order_id,kind,status,request,facts,question,updated_at)
                      VALUES (?,?,'stall','待核查',?,?,?,?)
                      ON CONFLICT(order_id,kind) DO UPDATE SET status='待核查', facts=excluded.facts,
                          updated_at=excluded.updated_at WHERE goal_tasks.status!='待核查' OR goal_tasks.facts!=excluded.facts""",
                   (goal["id"], order, "继续跟进包裹到货",
                    f"{logistics.EVENT_LABELS[event['kind']]}，节点 {event['event_id']} 已超过 24 小时未更新",
                    "核对后续承运商节点", now))
    elif event:
        db.execute("""UPDATE goal_tasks SET status='物流已恢复', updated_at=?,resolution=?
                      WHERE order_id=? AND kind='stall' AND status='待核查'""",
                   (now, f"承运商更新为{logistics.EVENT_LABELS[event['kind']]}。", order))
    delivered = bool(event and event["kind"] == "delivered")
    db.execute("UPDATE shopping_goals SET status=?,next_check=?,wake_source=NULL,stop_reason=?,updated_at=? WHERE id=?",
               ("closed" if delivered else "watching", None if delivered else due_at(event, now),
                "承运商已记录签收" if delivered else None, now, goal["id"]))
    status = ("已签收，结束普通配送跟进" if delivered else "连续 24 小时没有新节点，已登记或复用核查待办"
              if stalled else "已核对最新物流，继续等待下一次检查")
    return {"order_id": order, "result": status,
            "task_ids": [task["id"] for task in tasks(db, goal)],
            "next_check": None if delivered else stamp(due_at(event, now))}


def batch_required(db, goal, trigger, actions):
    # One snapshot and dispatch. Optional history and transaction rechecks stay separate.
    readings = (("catalogue", lambda: catalogue_with_titles(db)),
                ("quotes", lambda: quote_options(db)),
                ("preferences", lambda: preferences(db, goal)))
    facts, receipts = {}, []
    with db:
        begin_write(db)
        latest = require_goal(db, goal["customer"], goal["id"])
        if latest["version"] != goal["version"] or latest["status"] != "planning":
            return None
        for action, (key, read) in zip(actions, readings):
            try:
                facts[key] = read()
            except (sqlite3.OperationalError, OSError):
                # Leave the missing action eligible in the normal planner.
                continue
            if key == "catalogue":
                ids = [item["sku"] for item in facts[key]]
            elif key == "quotes":
                ids = [f"quote:{item['id']}" for item in facts[key].values()]
            else:
                ids = [f"preference:{item['id']}" for item in facts[key]]
            record(db, goal, trigger, action, "合并读取本次比较所需资料", ids, {"evidence_count": len(ids)})
            receipts.append(dict(action=action, evidence=ids, receipt=db.execute("SELECT last_insert_rowid()").fetchone()[0]))
    phase1.start("goal", trigger=trigger, version=goal["version"], allowed=actions, source="rule", skip="batch")
    phase1.finish(action="batch", children=receipts, changed=False)
    return facts


def unchanged_timer(db, goal):
    with db:
        begin_write(db)
        current = require_goal(db, goal["customer"], goal["id"])
        now = clock(db)
        if (current["version"] != goal["version"] or current["status"] != "watching"
                or current["wake_source"] or current["next_check"] is None or current["next_check"] > now):
            return None
        event = shipment_evidence(db, current)
        if (not event or event["kind"] not in ("pickup", "transit")
                or not 0 <= now - event["happened_at"] < logistics.STALL_SECONDS or tasks(db, current)):
            return None
        previous = db.execute("""SELECT evidence FROM goal_activity WHERE goal_id=? AND version=?
            AND action='review_delivery' ORDER BY id DESC LIMIT 1""", (current["id"], current["version"])).fetchone()
        evidence = [event["event_id"]]
        if not previous or json.loads(previous["evidence"]) != evidence:
            return None
        receipt = review_delivery(db, current, "timer", event)
        record(db, current, "timer", "review_delivery", "同一节点未达停滞阈值", evidence, receipt)
        rid = db.execute("SELECT last_insert_rowid()").fetchone()[0]
    phase1.committed(rid, "review_delivery", evidence)
    phase1.start("goal", trigger="timer", version=goal["version"], allowed=["review_delivery"],
                 source="rule", skip="unchanged")
    phase1.finish(action="review_delivery", receipt=rid, evidence=evidence, changed=True)
    return receipt["result"]


def plan(db, goal, trigger, complete):
    if goal["status"] not in ("planning", "watching"):
        return "当前目标已暂停或结束。"
    if trigger in AUTO_TRIGGER and goal["status"] != "watching":
        return None
    if trigger == "timer" and phase1.enabled("event_driven"):
        result = unchanged_timer(db, goal)
        if result is not None:
            return result
    missing = "这次最晚需要什么时候收到？例如「周四晚上 8 点前」。" if goal["deadline"] is None else (
        "这次的最高到手预算是多少元？" if goal["budget"] is None else None)
    facts = {}
    reply = None
    for step in range(6):
        if goal["status"] == "watching":
            actions = ("read_delivery",) if "event" not in facts else ("review_delivery", "wait")
        elif missing:
            actions = ("ask",)
        else:
            actions = tuple(name for key, name in (("catalogue", "read_catalogue"), ("quotes", "read_delivery"),
                            ("preferences", "read_preferences")) if key not in facts)
            if not actions:
                check_history = goal["purpose"] == "self" and not facts["preferences"] and "history" not in facts
                actions = ("recommend", "read_history") if check_history else ("recommend",)
        if (step == 0 and phase1.enabled("batch_tool_calls") and goal["status"] == "planning"
                and actions == ("read_catalogue", "read_delivery", "read_preferences")):
            facts = batch_required(db, goal, trigger, actions)
            if facts is None:
                return "目标已更新，请查看当前进度。"
            continue
        try:
            now = clock(db)
            context = {"trigger": trigger, "status": goal["status"], "purpose": goal["purpose"],
                       "budget_cents": goal["budget"], "deadline": stamp(goal["deadline"]),
                       "simulated_now": stamp(now), "missing": missing,
                       "evidence": {k: ({"ml": v["ml"], "grams": v["grams"]} if v else None) if k == "history" else v
                                    for k, v in facts.items()}}
            if goal["status"] == "watching" and "event" in facts:
                context.update(scope="self", confirmed=bool(goal["order_id"]))
                if facts["event"]:
                    event = facts["event"]
                    open_tasks = [t["kind"] for t in tasks(db, goal) if t["status"] == "待核查"]
                    context["evidence"]["event"] = dict(
                        event, happened_at_iso=stamp(event["happened_at"]),
                        elapsed_seconds=now-event["happened_at"], stall_seconds=logistics.STALL_SECONDS,
                        pending_review=bool(open_tasks), pending_task_kinds=open_tasks)
            action = phase1.select(complete, context, actions, goal,
                                   phase1.enabled("compact_context") and bool(pending_summary(db, goal)))
        except (ValueError, KeyError, TypeError, OSError, AttributeError, RuntimeError, IndexError) as error:
            with db:
                begin_write(db)
                latest = require_goal(db, goal["customer"], goal["id"])
                if latest["version"] == goal["version"] and latest["status"] == goal["status"]:
                    if goal["status"] == "watching":
                        db.execute("UPDATE shopping_goals SET next_check=? WHERE id=?", (clock(db) + 300, goal["id"]))
                    record(db, goal, trigger, "model_unavailable", "可用的模型决策未返回",
                           receipt={"result": "未执行业务写入", "error": type(error).__name__,
                                    "proposal_issue": phase1.proposal_issue(error),
                                    "http_status": getattr(error, "code", None), "available_actions": actions,
                                    "transport_cause": type(error.reason).__name__ if hasattr(error, "reason") else None})
            return "模型暂时无法完成这次判断。请稍后重试。"
        proposed = action
        audit = {}
        evidence = []
        if action == "read_catalogue":
            facts["catalogue"] = catalogue_with_titles(db)
            evidence = [item["sku"] for item in facts["catalogue"]]
        elif action == "read_preferences":
            facts["preferences"] = preferences(db, goal)
            evidence = [f"preference:{item['id']}" for item in facts["preferences"]]
        elif action == "read_history":
            facts["history"] = verified_history(db, goal)
            evidence = [f"history:{facts['history']['id']}"] if facts["history"] else []
        elif action == "read_delivery":
            if goal["order_id"]:
                event = shipment_evidence(db, goal)
                facts["event"] = {key: event[key] for key in ("event_id", "kind", "happened_at")} if event else None
                evidence = [event["event_id"]] if event else []
            else:
                facts["quotes"] = quote_options(db)
                evidence = [f"quote:{item['id']}" for item in facts["quotes"].values()]
        with db:
            begin_write(db)
            latest = require_goal(db, goal["customer"], goal["id"])
            if latest["version"] != goal["version"] or latest["status"] != goal["status"]:
                phase1.finish(proposed=proposed, action=None, changed=False, discarded="stale_goal")
                return "目标已更新，请查看当前进度。"
            if trigger in AUTO_TRIGGER and (latest["next_check"] is None or latest["next_check"] > clock(db)):
                phase1.finish(proposed=proposed, action=None, changed=False, discarded="not_due")
                return None
            receipt = {"evidence_count": len(evidence)}
            if action == "ask":
                reply = missing
                receipt = {"question": reply}
            elif action == "recommend":
                summary = pending_summary(db, goal)
                fresh = {"catalogue": catalogue_with_titles(db), "quotes": quote_options(db),
                         "preferences": preferences(db, goal)}
                if "history" in facts:
                    fresh["history"] = facts["history"]
                result = recommendation(goal, fresh, clock(db), summary)
                if summary:
                    product = next(item for item in fresh["catalogue"] if item["sku"] == summary["sku"])
                    quote = fresh["quotes"].get(summary["sku"], {})
                    if (summary["sku"] not in result["skus"] or product["price_cents"] != summary["total_cents"]
                            or summary["quote_id"] != quote.get("id")):
                        db.execute("UPDATE shopping_goals SET version=version+1 WHERE id=?", (goal["id"],))
                        result["text"] += "\n原购买摘要已失效。如需下单，请重新选择和确认。"
                db.execute("UPDATE shopping_goals SET recommendation=?,updated_at=? WHERE id=?",
                           (json.dumps(result, ensure_ascii=False), clock(db), goal["id"]))
                reply, evidence = result["text"], result["evidence"]
                receipt = {"skus": result["skus"]}
            elif action in ("review_delivery", "wait"):
                event = shipment_evidence(db, goal)
                before = delivery_state(db, latest)
                needs_review = event and (event["kind"] == "delivered" or
                    (event["kind"] in ("pickup", "transit") and event["happened_at"] <= clock(db) - logistics.STALL_SECONDS)
                    or any(task["status"] == "待核查" for task in tasks(db, goal)))
                if action == "review_delivery" or needs_review:
                    action = "review_delivery"
                    receipt = review_delivery(db, goal, trigger, event)
                else:
                    next_check = due_at(event, clock(db))
                    db.execute("UPDATE shopping_goals SET next_check=?,wake_source=NULL WHERE id=?", (next_check, goal["id"]))
                    receipt = {"result": "运输状态正常，等待下一次检查", "next_check": stamp(next_check)}
                evidence = [event["event_id"]] if event else []
                after = delivery_state(db, require_goal(db, goal["customer"], goal["id"]))
                audit = dict(proposed=proposed, corrected=action != proposed, before_state=before,
                             after_state=after, observed=context["evidence"].get("event"))
                reply = receipt["result"]
            reasons = {"ask": "缺少影响选购的条件", "recommend": "按现有预算、库存、配送和偏好重新比较",
                       "wait": "保留配送跟进", "review_delivery": "按最新物流核对是否需要处理",
                       "read_preferences": "仅查当前买家适用于本次用途的偏好",
                       "read_history": "仅查当前买家可核实商品规格的购买记录",
                       "read_catalogue": "查当前库存、到手价和规格", "read_delivery": "核查承运商配送记录"}
            record(db, goal, trigger, action, reasons[action], evidence, receipt)
            receipt_id = db.execute("SELECT last_insert_rowid()").fetchone()[0]
        phase1.committed(receipt_id, action, evidence)
        phase1.finish(action=action, receipt=receipt_id, evidence=evidence,
                      changed=before != after if audit else action == "recommend", **audit)
        if reply is not None:
            return reply
    with db:
        record(db, goal, trigger, "stop", "达到本轮操作上限", receipt={"result": "等待新信息"})
    return "这轮还缺少足够的商品或配送资料。请补充条件后重试。"


def buyer_message(db, customer, message, complete):
    if not eligible(db, customer):
        return None
    goal = owned(db, customer)
    if ORDER_CANCEL.search(message):
        number = ORDER_NUMBER.search(message)
        if not goal or not goal["order_id"] or (number and number[0].upper() != goal["order_id"]):
            return "请在当前购物目标中选定本人可取消的模拟订单。"
        return prepare_order_cancellation(db, customer, goal["id"])
    new_request = START_GOAL.search(message)
    correction = CORRECTION.search(message)
    if goal is None and not new_request:
        return None
    if new_request and (goal is None or goal["status"] not in ACTIVE):
        with db:
            begin_write(db)
            other = owned(db, customer)
            if not other or other["status"] not in ACTIVE:
                db.execute("INSERT INTO shopping_goals(id,customer,updated_at) VALUES (?,?,?)",
                           ("GOAL-" + secrets.token_hex(6), customer, clock(db)))
        goal = owned(db, customer)
    if re.search(r"签收.*(?:没|未)收到|显示签收|实际未收到|我没收到", message) and goal["order_id"]:
        return dispute(db, customer, goal["id"], message)
    if re.search(r"已取回|确认取回|已经拿到包裹", message) and goal["status"] == "dispute":
        return close_dispute(db, customer, goal["id"])
    if re.search(r"暂停跟进|停止跟进|取消跟进|恢复跟进", message):
        operation = "pause" if "暂停" in message else "resume" if "恢复" in message else "cancel"
        return control(db, customer, goal["id"], operation, complete)
    if re.search(r"查看.*偏好|用了.*偏好|什么偏好", message):
        prefs = preferences(db, goal)
        return ("本次使用您说的「" + prefs[0]["quote"] + f"」（偏好证据 #{prefs[0]['id']}，仅自用）。可直接在这里纠正。"
                if prefs else "本次没有用个人偏好。您可以告诉我这次希望优先考虑什么。")
    if goal["status"] == "dispute" and re.search(r"处理结果|核查进度|核查结果", message):
        task = next(item for item in tasks(db, goal) if item["kind"] == "dispute")
        return task["resolution"] or "签收争议仍在核查，处理后可以在当前目标查看结论。"
    if correction:
        with db:
            begin_write(db)
            db.execute("""INSERT INTO goal_preferences(customer,preference,scope,quote,effective_at)
                          VALUES (?,?,'self',?,?)""", (customer, "light" if re.search(r"轻便|轻一点", correction[0]) else "large",
                                                       message, clock(db)))
            db.execute("UPDATE shopping_goals SET version=version+1 WHERE id=?", (goal["id"],))
            goal = require_goal(db, customer, goal["id"])
            record(db, goal, "buyer", "preference_corrected", "按买家的纠正更新自用偏好",
                   [f"preference:{db.execute('SELECT last_insert_rowid()').fetchone()[0]}"], {"scope": "self"})
        if goal["status"] != "planning" or goal["purpose"] == "gift":
            return "已保存您纠正的自用偏好。送礼时我会按收礼人的需求重新选。"
        return plan(db, goal, "buyer", complete)
    if goal["status"] != "planning":
        return None
    purchase = PURCHASE.search(message)
    if purchase:
        result = json.loads(goal["recommendation"] or "{}")
        sku = re.search(r"CUP-[SLM]", message, re.I)
        sku = sku[0].upper() if sku else next(iter(result.get("skus", ())), "")
        return proposal(db, goal, sku)
    if (new_request or PRICE.search(message) or deadline_value(message, clock(db)) is not None
            or re.search(r"这次送人|送给|送人|给别人|这次自用|给自己|这次自己用|接受到货|重新推荐|重新比较", message)):
        with db:
            begin_write(db)
            goal = edit(db, require_goal(db, customer, goal["id"]), message)
            record(db, goal, "buyer", "goal_constraints", "采纳当前买家的目标条件",
                   receipt={"budget": goal["budget"], "deadline": stamp(goal["deadline"]), "purpose": goal["purpose"]})
        return plan(db, goal, "buyer", complete)
    return None


def confirm(db, customer, goal_id, token, complete):
    with db:
        begin_write(db)
        goal = require_goal(db, customer, goal_id)
        summary = db.execute("SELECT * FROM goal_confirmations WHERE token=? AND goal_id=?", (token, goal_id)).fetchone()
        if not summary:
            raise ValueError("找不到这份购买摘要。")
        if summary["order_id"]:
            return "已确认模拟订单 " + summary["order_id"] + "。"
        if summary["version"] != goal["version"] or goal["status"] != "planning":
            raise ValueError("购买条件已更新，请核对新的购买摘要。")
        items, _ = rank(goal, catalogue_with_titles(db), quote_options(db), preferences(db, goal), clock(db))
        selected = next((item for item in items if item["sku"] == summary["sku"]), None)
        stale = (not selected or selected["price_cents"] != summary["total_cents"] or
                 selected["shop"] != summary["shop"] or selected["quote"].get("id") != summary["quote_id"])
        if stale:
            db.execute("UPDATE shopping_goals SET version=version+1 WHERE id=?", (goal_id,))
            goal = require_goal(db, customer, goal_id)
            result = recommendation(goal, {"catalogue": catalogue_with_titles(db), "quotes": quote_options(db),
                                            "preferences": preferences(db, goal)}, clock(db), summary)
            db.execute("UPDATE shopping_goals SET recommendation=? WHERE id=?",
                       (json.dumps(result, ensure_ascii=False), goal_id))
            record(db, goal, "buyer", "purchase_changed", "交易复核发现购买条件变化",
                   result["evidence"], {"orders_written": 0})
            return "库存、价格或配送条件已变化。请核对更新后的推荐，重新选择并确认。\n" + result["text"]
        now = clock(db)
        order = "CUP-ORD-" + secrets.token_hex(6).upper()
        waybill = "MOCK-" + order
        carrier = selected["quote"].get("carrier", "模拟快递")
        db.execute("UPDATE goal_products SET stock=stock-1 WHERE sku=?", (summary["sku"],))
        db.execute("INSERT INTO orders VALUES (?,?,?,'已付款',NULL,NULL,?)",
                   (order, customer, selected["title"], f"{summary['total_cents'] / 100:.2f}"))
        db.execute("INSERT INTO order_details VALUES (?,?)", (order, stamp(now)[:10]))
        db.execute("INSERT INTO order_lines VALUES (?,?,?,?,'保温杯',1,NULL,'CNY',1)",
                   (order, summary["sku"], selected["title"], SHOP))
        db.execute("INSERT INTO portal_orders VALUES (?,?,?,?,?)",
                   (order, summary["sku"], stamp(now), summary["total_cents"], waybill))
        db.execute("INSERT INTO logistics_shipments VALUES (?,?,?)", (order, carrier, waybill))
        db.execute("INSERT INTO logistics_events VALUES (?,?,?,'payment','')", (order, "sim-payment", now))
        if returns.available(db):
            returns.capture_payment(db, order, summary["sku"], summary["total_cents"], "goal-payment:" + order)
        db.execute("UPDATE goal_confirmations SET order_id=? WHERE token=?", (order, token))
        db.execute("""UPDATE shopping_goals SET order_id=?,status=?,next_check=?,stop_reason=?,updated_at=? WHERE id=?""",
                   (order, "watching" if goal["follow"] else "closed", now + 6 * 3600 if goal["follow"] else None,
                    None if goal["follow"] else "买家没有要求跟进", now, goal_id))
        record(db, goal, "buyer", "purchase_confirmed", "复核目标版本、到手价、配送和库存后模拟下单",
               [summary["sku"], f"quote:{summary['quote_id']}"], {"order_id": order, "total_cents": summary["total_cents"],
                   "payment": "simulated", "waybill": waybill})
    return f"已确认模拟订单 {order}。" + ("我会在后台继续跟进配送。" if goal["follow"] else "")


def control(db, customer, goal_id, operation, complete):
    with db:
        begin_write(db)
        goal = require_goal(db, customer, goal_id)
        result = {"pause": "已暂停当前目标。", "resume": "已恢复当前目标。", "cancel": "已停止跟进，已购订单保留。"}
        if operation == "resume" and goal["status"] == "paused":
            dispute_task = any(task["kind"] == "dispute" and task["status"] != "已结案" for task in tasks(db, goal))
            status = "dispute" if dispute_task else "watching" if goal["order_id"] else "planning"
        elif operation in ("pause", "cancel") and goal["status"] in ACTIVE:
            status = "paused" if operation == "pause" else "cancelled"
            if status == goal["status"]:
                return result[operation]
        else:
            raise ValueError("当前目标不支持这项操作。")
        db.execute("""UPDATE shopping_goals SET status=?,version=version+1,next_check=?,wake_source=NULL,
                      stop_reason=?,updated_at=? WHERE id=?""", (status, clock(db) if status == "watching" else None,
                         result[operation] if status in ("paused", "cancelled") else None, clock(db), goal_id))
        goal = require_goal(db, customer, goal_id)
        record(db, goal, "buyer", operation, "客户调整跟进状态", receipt={"status": status, "order_id": goal["order_id"]})
    return result[operation]


def cancellation_view(db, order_id):
    row = db.execute("""SELECT c.token,c.amount_cents,c.ticket_id,t.status,l.amount AS refunded
                        FROM goal_order_cancellations c LEFT JOIN tickets t ON t.id=c.ticket_id
                        LEFT JOIN ledger l ON l.ticket=c.ticket_id WHERE c.order_id=?""", (order_id,)).fetchone()
    if row is None:
        return None
    return {"amount_cents": row["amount_cents"], "token": row["token"] if row["ticket_id"] is None else None,
            "ticket_id": row["ticket_id"], "status": row["status"], "refunded": row["refunded"]}


def cancellable_purchase(db, goal):
    purchase = db.execute("""
        SELECT c.sku,c.quantity,c.total_cents,o.paid,o.status
        FROM goal_confirmations c JOIN orders o ON o.id=c.order_id
        WHERE c.goal_id=? AND c.order_id=? AND o.customer=?
    """, (goal["id"], goal["order_id"], goal["customer"])).fetchone()
    shipment = shipment_evidence(db, goal)
    if not purchase or purchase["status"] != "已付款" or not shipment or shipment["kind"] != "payment":
        raise ValueError("仅支持取消已付款、尚未出库的模拟订单。")
    if payable_amount(purchase["paid"]) != f"{purchase['total_cents'] / 100:.2f}":
        raise ValueError("实付与购买记录不一致，请联系售后核实。")
    if db.execute("""SELECT 1 FROM tickets WHERE order_id=?
                     AND (quantity IS NULL OR status NOT IN (?,?))""", (goal["order_id"], REJECTED, WITHDRAWN)).fetchone():
        raise ValueError("该订单已有售后记录，请联系售后核实。")
    return purchase


def prepare_order_cancellation(db, customer, goal_id):
    with db:
        begin_write(db)
        goal = require_goal(db, customer, goal_id)
        current = cancellation_view(db, goal["order_id"])
        if current and current["ticket_id"]:
            return "订单已取消，请查看原退款申请的进度。"
        purchase = cancellable_purchase(db, goal)
        if not current or current["amount_cents"] != purchase["total_cents"]:
            db.execute("""INSERT INTO goal_order_cancellations(order_id,token,amount_cents) VALUES (?,?,?)
                          ON CONFLICT(order_id) DO UPDATE SET token=excluded.token,amount_cents=excluded.amount_cents""",
                       (goal["order_id"], secrets.token_urlsafe(24), purchase["total_cents"]))
            record(db, goal, "buyer", "order_cancel_draft", "已核对实付与未出库状态",
                   [goal["order_id"]], {"amount_cents": purchase["total_cents"]})
    return "请核对订单和金额。确认后将停止发货，并提交模拟退款申请给财务审批。"


def decide_order_cancellation(db, customer, goal_id, token, *, confirm):
    with db:
        begin_write(db)
        goal = require_goal(db, customer, goal_id)
        order_id = goal["order_id"]
        draft = db.execute("SELECT * FROM goal_order_cancellations WHERE order_id=? AND token=?",
                           (order_id, token)).fetchone()
        if not draft:
            raise ValueError("取消确认已失效，请重新核对订单。")
        if draft["ticket_id"]:
            return f"订单已取消。退款申请 #{draft['ticket_id']} 可查看进度。"
        if not confirm:
            db.execute("DELETE FROM goal_order_cancellations WHERE order_id=?", (order_id,))
            return "已关闭取消确认，订单继续履约。"
        purchase = cancellable_purchase(db, goal)
        if purchase["total_cents"] != draft["amount_cents"]:
            raise ValueError("实付金额已变化，请重新确认。")
        updated = db.execute("UPDATE goal_products SET stock=stock+? WHERE sku=?", (purchase["quantity"], purchase["sku"]))
        if updated.rowcount != 1:
            raise ValueError("库存记录需要人工核实。")
        db.execute("UPDATE orders SET status='已取消',shipping=NULL WHERE id=?", (order_id,))
        db.execute("""UPDATE shopping_goals SET status='closed',next_check=NULL,wake_source=NULL,
                      stop_reason='买家已取消订单',version=version+1,updated_at=? WHERE id=?""", (clock(db), goal_id))
        ticket = db.execute("""INSERT INTO tickets(order_id,reason,status,amount_cents)
                               VALUES (?,'未出库，买家确认取消订单',?,?)""",
                            (order_id, PENDING_REVIEW, draft["amount_cents"])).lastrowid
        db.execute("UPDATE goal_order_cancellations SET ticket_id=? WHERE order_id=?", (ticket, order_id))
        record(db, goal, "buyer", "order_cancel_confirmed", "锁定发货、恢复库存并提交退款审批",
               [order_id, f"ticket:{ticket}"], {"ticket_id": ticket, "amount_cents": draft["amount_cents"]})
    return f"订单已取消。退款申请 #{ticket} 已提交财务复核。"


def accept_event(db, order_id, event_id, kind, value):
    goal = db.execute("SELECT * FROM shopping_goals WHERE order_id=?", (order_id,)).fetchone()
    if not goal:
        raise ValueError("该单没有关联购物目标。")

    def on_event():
        db.execute("""UPDATE shopping_goals SET next_check=?,wake_source='logistics'
                      WHERE id=? AND status='watching'""", (clock(db), goal["id"]))
        if kind == "delivered" and returns.available(db):
            returns.capture_receipt(db, order_id, logistics.timestamp(value), "confirmed", event_id)

    return logistics.replay(db, order_id, event_id, kind, value, now_override=clock(db), on_event=on_event)


def dispute(db, customer, goal_id, message):
    with db:
        begin_write(db)
        goal = require_goal(db, customer, goal_id)
        latest = shipment_evidence(db, goal)
        if not latest or latest["kind"] != "delivered":
            raise ValueError("尚未查到这笔订单有签收记录。")
        prior = db.execute("SELECT * FROM goal_tasks WHERE order_id=? AND kind='dispute'", (goal["order_id"],)).fetchone()
        if prior:
            return prior["resolution"] or "该签收争议已登记，客服正在处理。"
        if returns.available(db):
            returns.capture_receipt(db, goal["order_id"], latest["happened_at"], "disputed", latest["event_id"])
        db.execute("""INSERT INTO goal_tasks(goal_id,order_id,kind,status,request,facts,question,updated_at)
                      VALUES (?,?,'dispute','待认领',?,?,?,?)""",
                   (goal_id, goal["order_id"], message,
                    f"承运商记录 {time_text(latest['happened_at'])} 已签收，节点 {latest['event_id']}。",
                    "核查签收凭证、代收地点和包裹实际去向。", clock(db)))
        db.execute("""UPDATE shopping_goals SET status='dispute',next_check=NULL,wake_source=NULL,stop_reason=NULL,
                      version=version+1 WHERE id=?""", (goal_id,))
        record(db, goal, "buyer", "dispute_opened", "买家报告签收后未收到", [latest["event_id"]],
               {"order_id": goal["order_id"], "task_id": db.execute("SELECT last_insert_rowid()").fetchone()[0]})
    return "已向客服提交签收核查，您可以在当前目标查看进展。"


def staff_queue(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='goal_tasks'").fetchone():
        return []
    return [dict(row) for row in db.execute("""SELECT t.*,g.customer FROM goal_tasks t
           JOIN shopping_goals g ON g.id=t.goal_id ORDER BY t.id DESC""")]


def staff_update(db, username, task_id, action, result=None):
    with db:
        begin_write(db)
        row = db.execute("SELECT * FROM goal_tasks WHERE id=? AND kind='dispute'", (task_id,)).fetchone()
        if row is None:
            raise ValueError("找不到该签收核查。")
        if action == "claim" and row["status"] == "待认领":
            status = "人工核查中"
        elif action == "resolve" and row["status"] == "人工核查中" and row["assignee"] == username and result:
            status = "待买家确认取回"
        else:
            raise ValueError("请核对任务状态，并由认领客服填写处理结论。")
        db.execute("UPDATE goal_tasks SET assignee=?,status=?,resolution=?,updated_at=? WHERE id=?",
                   (username, status, result, clock(db), task_id))
        goal = db.execute("SELECT * FROM shopping_goals WHERE id=?", (row["goal_id"],)).fetchone()
        record(db, goal, "staff", action, "人工处理签收争议", [f"task:{task_id}"], {"status": status})


def close_dispute(db, customer, goal_id):
    with db:
        begin_write(db)
        goal = require_goal(db, customer, goal_id)
        changed = db.execute("""UPDATE goal_tasks SET status='已结案',updated_at=?
                                WHERE goal_id=? AND kind='dispute' AND status='待买家确认取回'""",
                             (clock(db), goal_id)).rowcount
        if not changed:
            raise ValueError("客服处理结论回填后，才可以确认取回并结案。")
        if returns.available(db):
            returns.capture_receipt(db, goal["order_id"], clock(db), "confirmed", "buyer-recovered:" + goal_id)
        db.execute("""UPDATE shopping_goals SET status='closed',next_check=NULL,stop_reason='买家已确认取回',
                      version=version+1 WHERE id=?""", (goal_id,))
        record(db, goal, "buyer", "dispute_closed", "买家确认取回包裹", receipt={"order_id": goal["order_id"]})
    return "已记录您取回包裹，签收核查已结案。"
