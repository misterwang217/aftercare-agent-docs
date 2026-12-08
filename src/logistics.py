"""Persisted logistics replay for synthetic orders."""

from datetime import datetime, timedelta, timezone

from partial_returns import begin_write


SCHEMA = """
CREATE TABLE IF NOT EXISTS logistics_clock(id INTEGER PRIMARY KEY CHECK(id=1), instant INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS logistics_shipments(order_id TEXT PRIMARY KEY, carrier TEXT NOT NULL, waybill TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS logistics_events(
    order_id TEXT NOT NULL, event_id TEXT NOT NULL, happened_at INTEGER NOT NULL,
    kind TEXT NOT NULL, note TEXT NOT NULL,
    PRIMARY KEY(order_id,event_id), UNIQUE(order_id,happened_at));
CREATE TABLE IF NOT EXISTS logistics_followups(
    order_id TEXT PRIMARY KEY, status TEXT NOT NULL, opened_at INTEGER NOT NULL, updated_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS delivery_disputes(
    order_id TEXT PRIMARY KEY, opened_at INTEGER NOT NULL, closed_at INTEGER);
"""

LOCAL_TIME = timezone(timedelta(hours=8))
START_TIME = "2026-01-01T00:00:00+08:00"
STALL_SECONDS = 24 * 60 * 60
EVENT_LABELS = {
    "payment": "已付款", "dispatch": "已出库", "pickup": "已揽收",
    "transit": "运输中", "delivered": "已签收",
}
NEXT_EVENTS = {
    None: ("payment",), "payment": ("dispatch",), "dispatch": ("pickup",),
    "pickup": ("transit", "delivered"), "transit": ("transit", "delivered"), "delivered": (),
}
PENDING = "物流停滞，待跟进"
RECOVERED = "物流已恢复"
AWAITING_RECEIPT = "签收争议待客户确认取回"
CLOSED = "客户已确认取回，签收争议已结案"


def timestamp(value):
    try:
        instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if instant.utcoffset() is None or instant.microsecond:
            raise ValueError
        return int(instant.timestamp())
    except (ValueError, OverflowError, OSError):
        raise ValueError("时间须使用含时区和整秒的 ISO 8601 格式") from None


def _display(instant):
    return datetime.fromtimestamp(instant, LOCAL_TIME).isoformat()


def _clock(db):
    row = db.execute("SELECT instant FROM logistics_clock WHERE id=1").fetchone()
    if not row:
        raise ValueError("请先初始化物流演示")
    return row["instant"]


def seed(db):
    with db:
        begin_write(db)
        if not db.execute("SELECT 1 FROM logistics_shipments WHERE order_id='T401'").fetchone():
            if db.execute("SELECT 1 FROM orders WHERE id='T401'").fetchone():
                raise ValueError("演示单号 T401 已存在，未修改原订单")
            db.execute("INSERT INTO orders VALUES (?,?,?,?,?,?,?)",
                       ("T401", "demo", "物流演示包裹", "待付款", None, None, "99.00"))
            db.execute("INSERT INTO logistics_shipments VALUES (?,?,?)", ("T401", "演示快递", "DEMO-T401"))
        db.execute("INSERT OR IGNORE INTO logistics_clock VALUES (1,?)", (timestamp(START_TIME),))
        return view(db, "T401")


def _latest(db, order_id):
    return db.execute("SELECT * FROM logistics_events WHERE order_id=? ORDER BY happened_at DESC LIMIT 1",
                      (order_id,)).fetchone()


def _scan(db, now):
    db.execute("""
        INSERT INTO logistics_followups(order_id,status,opened_at,updated_at)
        SELECT e.order_id, ?, ?, ? FROM logistics_events e
        WHERE e.kind IN ('pickup','transit') AND e.happened_at<=?
        AND NOT EXISTS (SELECT 1 FROM logistics_events newer
                        WHERE newer.order_id=e.order_id AND newer.happened_at>e.happened_at)
        ON CONFLICT(order_id) DO UPDATE SET status=excluded.status, updated_at=excluded.updated_at
        WHERE logistics_followups.status!=excluded.status
        """, (PENDING, now, now, now - STALL_SECONDS))


def advance(db, value):
    now = timestamp(value)
    with db:
        begin_write(db)
        if now < _clock(db):
            raise ValueError("模拟时钟不能倒退")
        db.execute("UPDATE logistics_clock SET instant=? WHERE id=1", (now,))
        _scan(db, now)
        pending = db.execute("SELECT count(*) FROM logistics_followups WHERE status=?", (PENDING,)).fetchone()[0]
        return {"clock": _display(now), "pending": pending}


def replay(db, order_id, event_id, kind, value, note="", *, now_override=None, on_event=None):
    happened_at = timestamp(value)
    if kind not in EVENT_LABELS or not event_id.strip():
        raise ValueError("须提供有效的事件编号和类型")
    with db:
        begin_write(db)
        shipment = db.execute("SELECT * FROM logistics_shipments WHERE order_id=?", (order_id,)).fetchone()
        if not shipment:
            raise ValueError("该订单未启用物流演示")
        previous = db.execute("SELECT * FROM logistics_events WHERE order_id=? AND event_id=?",
                              (order_id, event_id)).fetchone()
        if previous:
            if (previous["kind"], previous["happened_at"], previous["note"]) != (kind, happened_at, note):
                raise ValueError("事件编号已使用，回放内容不一致")
            return view(db, order_id)
        if db.execute("SELECT 1 FROM orders WHERE id=? AND status='已取消'", (order_id,)).fetchone():
            raise ValueError("订单已取消，无法登记新的物流节点")
        now = _clock(db) if now_override is None else now_override
        last = _latest(db, order_id)
        if happened_at > now or (last and happened_at <= last["happened_at"]):
            raise ValueError("新事件须晚于已记录事件，且不能晚于模拟时钟")
        if kind not in NEXT_EVENTS[last["kind"] if last else None]:
            raise ValueError("物流事件顺序无效")
        db.execute("INSERT INTO logistics_events VALUES (?,?,?,?,?)", (order_id, event_id, happened_at, kind, note))
        label = EVENT_LABELS[kind]
        db.execute("UPDATE orders SET status=?,shipping=?,carrier=? WHERE id=?",
                   (label, label if kind != "payment" else None,
                    shipment["carrier"] if kind != "payment" else None, order_id))
        if on_event:
            on_event()
            return view(db, order_id)
        if kind in ("transit", "delivered"):
            db.execute("UPDATE logistics_followups SET status=?,updated_at=? WHERE order_id=? AND status=?",
                       (RECOVERED, now, order_id, PENDING))
        _scan(db, now)
        return view(db, order_id)


def _dispute_label(dispute):
    return CLOSED if dispute["closed_at"] is not None else AWAITING_RECEIPT


def view(db, order_id):
    shipment = db.execute("SELECT * FROM logistics_shipments WHERE order_id=?", (order_id,)).fetchone()
    if not shipment:
        return None
    events = db.execute("SELECT kind,happened_at FROM logistics_events WHERE order_id=? ORDER BY happened_at",
                        (order_id,)).fetchall()
    followup = db.execute("SELECT * FROM logistics_followups WHERE order_id=?", (order_id,)).fetchone()
    dispute = db.execute("SELECT * FROM delivery_disputes WHERE order_id=?", (order_id,)).fetchone()
    cancelled = db.execute("SELECT 1 FROM orders WHERE id=? AND status='已取消'", (order_id,)).fetchone()
    status = "已取消" if cancelled else EVENT_LABELS[events[-1]["kind"]] if events else "待付款"
    result = {"order_id": order_id, "status": status,
              "events": [{"status": EVENT_LABELS[row["kind"]], "at": _display(row["happened_at"])} for row in events],
              "followup": followup["status"] if followup else None,
              "dispute": _dispute_label(dispute) if dispute else None,
              "can_report": bool(events and events[-1]["kind"] == "delivered" and not dispute),
              "can_confirm": bool(dispute and dispute["closed_at"] is None)}
    if len(events) >= 2:
        result.update(carrier=shipment["carrier"], waybill=shipment["waybill"])
    return result


def customer_updates(db, customer):
    rows = db.execute("""
        SELECT o.id AS order_id, f.status AS followup, d.opened_at, d.closed_at
        FROM orders o LEFT JOIN logistics_followups f ON f.order_id=o.id
        LEFT JOIN delivery_disputes d ON d.order_id=o.id
        WHERE o.customer=? AND (f.order_id IS NOT NULL OR d.order_id IS NOT NULL) ORDER BY o.id
        """, (customer,))
    return [{"order_id": row["order_id"], "followup": row["followup"],
             "dispute": _dispute_label(row) if row["opened_at"] is not None else None} for row in rows]


def update_dispute(db, order_id, *, confirm):
    with db:
        begin_write(db)
        latest = _latest(db, order_id)
        if not latest or latest["kind"] != "delivered":
            raise ValueError("查到签收后才能处理签收争议")
        if confirm:
            found = db.execute("SELECT 1 FROM delivery_disputes WHERE order_id=?", (order_id,)).fetchone()
            if not found:
                raise ValueError("该订单没有待处理的签收争议")
            db.execute("UPDATE delivery_disputes SET closed_at=? WHERE order_id=? AND closed_at IS NULL",
                       (_clock(db), order_id))
        else:
            db.execute("INSERT OR IGNORE INTO delivery_disputes VALUES (?,?,NULL)", (order_id, _clock(db)))
        return view(db, order_id)
