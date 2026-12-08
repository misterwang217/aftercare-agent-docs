"""Order-line search and integer-cent returns for the synthetic P1 data."""

import re
from datetime import date, datetime, timedelta, timezone


MANUAL = "待资料核查"
REJECTED = "已拒绝"
WITHDRAWN = "已撤销"
ACTIVE_STATUS = ("待人工复核", "已批准", "模拟退款已登记")
SCHEMA = """
CREATE TABLE IF NOT EXISTS order_details (
    order_id TEXT PRIMARY KEY, ordered_on TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS order_lines (
    order_id TEXT NOT NULL, line_id TEXT NOT NULL, title TEXT NOT NULL,
    brand TEXT NOT NULL, category TEXT NOT NULL, quantity INTEGER NOT NULL CHECK(quantity > 0),
    paid_cents INTEGER, currency TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (order_id, line_id));
CREATE TRIGGER IF NOT EXISTS order_line_terms_version
AFTER UPDATE OF paid_cents, quantity, currency ON order_lines
WHEN NEW.version = OLD.version AND (NEW.paid_cents IS NOT OLD.paid_cents
    OR NEW.quantity IS NOT OLD.quantity OR NEW.currency IS NOT OLD.currency)
BEGIN
    UPDATE order_lines SET version = OLD.version + 1
    WHERE order_id = NEW.order_id AND line_id = NEW.line_id;
END;
"""
TICKETS_SCHEMA = """
    id INTEGER PRIMARY KEY, order_id TEXT NOT NULL, reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT '待人工复核', request_id TEXT UNIQUE,
    line_id TEXT, quantity INTEGER, amount_cents INTEGER, line_version INTEGER
"""


def migrate_tickets(db):
    with db:
        db.execute("BEGIN IMMEDIATE")
        columns = {row["name"] for row in db.execute("PRAGMA table_info(tickets)")}
        if "request_id" not in columns:
            db.execute(f"CREATE TABLE tickets_migrating ({TICKETS_SCHEMA})")
            db.execute("INSERT INTO tickets_migrating(id,order_id,reason,status) SELECT id,order_id,reason,status FROM tickets")
            db.execute("DROP TABLE tickets")
            db.execute("ALTER TABLE tickets_migrating RENAME TO tickets")
        db.execute("CREATE INDEX IF NOT EXISTS tickets_order_line ON tickets(order_id,line_id)")
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS legacy_one_per_order ON tickets(order_id) WHERE quantity IS NULL")


def begin_write(db):
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")


def last_month():
    today = datetime.now(timezone(timedelta(hours=8))).date()
    current = today.replace(day=1)
    return (current - timedelta(days=1)).replace(day=1), current - timedelta(days=1)


def order_lines(db, oid):
    return [dict(row) for row in db.execute(
        "SELECT line_id,title,brand,category,quantity FROM order_lines WHERE order_id=? ORDER BY line_id", (oid,)
    )]


def search(db, customer, filters):
    conditions = ["o.customer=?"]
    parameters = [customer]
    for key, compare in (("start_date", ">="), ("end_date", "<=")):
        if filters.get(key):
            try:
                value = date.fromisoformat(filters[key]).isoformat()
            except (TypeError, ValueError):
                raise ValueError("日期须为 YYYY-MM-DD") from None
            conditions.append(f"d.ordered_on {compare} ?")
            parameters.append(value)
    if filters.get("start_date") and filters.get("end_date") and filters["start_date"] > filters["end_date"]:
        raise ValueError("开始日期不可晚于结束日期")
    for key in ("brand", "category"):
        if filters.get(key):
            conditions.append(f"instr(lower(li.{key}),lower(?)) > 0")
            parameters.append(filters[key])
    if "quantity" in filters:
        quantity = filters["quantity"]
        if type(quantity) is not int or quantity < 1:
            raise ValueError("购入数量须为正整数")
        conditions.append("li.quantity=?")
        parameters.append(quantity)
    rows = db.execute(
        """SELECT o.id,o.title,o.status,d.ordered_on,li.line_id,li.brand,li.category,li.quantity
           FROM orders o LEFT JOIN order_details d ON d.order_id=o.id
           LEFT JOIN order_lines li ON li.order_id=o.id WHERE """
        + " AND ".join(conditions) + " ORDER BY d.ordered_on DESC,o.id,li.line_id",
        parameters,
    )
    return [dict(row) for row in rows]


def line_for(db, oid, line_id):
    lines = db.execute("SELECT * FROM order_lines WHERE order_id=? ORDER BY line_id", (oid,)).fetchall()
    if line_id:
        for line in lines:
            if line["line_id"] == line_id:
                return line
        raise ValueError("该订单没有这条商品行")
    if len(lines) > 1:
        raise ValueError("请先确认要退的商品行")
    return lines[0] if lines else None


def money(cents):
    return f"{cents // 100}.{cents % 100:02d}"


def order_terms(db, order, line, payable_amount):
    if (line is None or line["paid_cents"] is None or line["currency"] != "CNY"
            or not (order["shipping"] == "已签收" or order["status"] == "已签收")):
        return False
    paid = db.execute("SELECT paid_cents,currency FROM order_lines WHERE order_id=?", (order["id"],)).fetchall()
    if any(row["paid_cents"] is None or row["paid_cents"] < 0 or row["currency"] != "CNY" for row in paid):
        return False
    try:
        return money(sum(row["paid_cents"] for row in paid)) == payable_amount(order["paid"])
    except ValueError:
        return False


def historical_scope(db, oid):
    row = db.execute(
        """SELECT t.status,l.ticket AS booked FROM tickets t LEFT JOIN ledger l ON l.ticket=t.id
           WHERE t.order_id=? AND t.quantity IS NULL""", (oid,)
    ).fetchone()
    if row and (row["booked"] is not None or row["status"] == "模拟退款已登记"):
        raise ValueError("历史整单退款已占用原单全部可退额度")
    return row is not None and row["status"] not in (REJECTED, WITHDRAWN)


def allocated(db, oid, line_id):
    return db.execute(
        """SELECT coalesce(sum(quantity),0),coalesce(sum(amount_cents),0)
           FROM tickets WHERE order_id=? AND line_id=? AND status IN (?,?,?)""",
        (oid, line_id, *ACTIVE_STATUS),
    ).fetchone()


def quote(db, order, line_id, quantity, payable_amount):
    if type(quantity) is not int or quantity < 1:
        raise ValueError("退货数量须为正整数")
    oid = order["id"]
    historical_open = historical_scope(db, oid)
    line = line_for(db, oid, line_id)
    if line is None:
        return None, None, None
    if quantity > line["quantity"]:
        raise ValueError("退货数量不能超过购入数量")
    if historical_open or not order_terms(db, order, line, payable_amount):
        return line["line_id"], line["version"], None
    used_qty, used_cents = allocated(db, oid, line["line_id"])
    remaining_qty = line["quantity"] - used_qty
    available = line["paid_cents"] - used_cents
    if quantity > remaining_qty:
        raise ValueError("退货数量超过剩余可退数量")
    cents = available * quantity // remaining_qty
    if cents <= 0:
        return line["line_id"], line["version"], None
    return line["line_id"], line["version"], cents


def verify_refundable(db, ticket, order, payable_amount):
    line = line_for(db, ticket["order_id"], ticket["line_id"])
    if (historical_scope(db, ticket["order_id"]) or not order_terms(db, order, line, payable_amount)
            or line["version"] != ticket["line_version"]):
        raise ValueError("履约、分摊或历史退款信息需要人工核实")
    used_qty, used_cents = allocated(db, ticket["order_id"], ticket["line_id"])
    if (ticket["amount_cents"] is None or ticket["amount_cents"] <= 0
            or not ticket["quantity"] <= used_qty <= line["quantity"]
            or not ticket["amount_cents"] <= used_cents <= line["paid_cents"]):
        raise ValueError("该申请的剩余退款额度需要人工核实")
    return money(ticket["amount_cents"])


def seed(db):
    """Two same-month candidates, leaving the existing demo orders intact."""
    start, _ = last_month()
    with db:
        for number, day in ((301, 5), (302, 12)):
            oid = f"T{number}"
            color = "蓝色" if number == 301 else "灰色"
            inserted = db.execute(
                "INSERT OR IGNORE INTO orders VALUES (?,?,?,?,?,?,?)",
                (oid, "demo", f"青禾双肩包·{color}",
                 "已发货", "已签收", "示例快递", "150.00"),
            )
            if inserted.rowcount:
                db.execute("INSERT INTO order_details VALUES (?,?)", (oid, start.replace(day=day).isoformat()))
                db.execute("INSERT INTO order_lines VALUES (?,?,?,?,?,?,?,?,?)",
                           (oid, "L1", "青禾双肩包", "青禾", "背包", 2, 15000, "CNY", 1))


CHINESE_QUANTITIES = dict(zip("一二三四五六七八九十", range(1, 11)), 两=2)


def demo_quantity(text):
    match = re.search(r"([0-9]+|[一二两三四五六七八九十])\s*件", text)
    if not match:
        return None
    value = match[1]
    return int(value) if value.isascii() else CHINESE_QUANTITIES[value]
