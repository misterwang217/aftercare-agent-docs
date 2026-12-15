"""Deterministic local return and exchange state machine with trusted receipts."""

import hashlib
import re
import sqlite3
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from logistics import LOCAL_TIME
from partial_returns import REJECTED, WITHDRAWN, begin_write


POLICY_TEXT = (
    "演示店铺按商品实际收货日期办理。签收当天至第 7 天，适用无理由且商品完好的可申请退货，"
    "换货另需核对目标规格库存。质量问题从收货当天可申请，可先用文字描述。"
    "第 8 至 14 天办理店铺质量售后，第 15 天起的质量、保修或签收争议由人工核实。"
    "办理本人订单前请登录。"
)
PRIVATE_ERROR = "当前账号没有可办理的商品行。"
ORDER = re.compile(r"(?:CUP-ORD-[A-F0-9]+|ORD-[0-9]+)", re.I)
INTENT = re.compile(r"申请退换货|申请售后|申请退款|申请退|申请换|(?:想|要|直接|帮我|我要|我想)(?:退|换货|更换)|^(?:退货|换货)[。！!]?$")
POLICY_QUERY = re.compile(r"退换货政策|退换政策|无理由|几天能退|退货规则|换货规则")
NO_ACTION = re.compile(r"能(?:不能)?(?:退|换)|可不可以|能否|是否|怎么|条件|政策|规则|^请问")
WAYBILL = re.compile(r"[A-Za-z0-9-]{5,60}")
EVIDENCE_TYPES = ("image/jpeg", "image/png", "image/webp", "video/mp4", "video/webm", "application/pdf")
EVIDENCE_LIMIT = 8 * 1024 * 1024
STATES = {
    "review": "待商家确认", "manual": "待人工核实", "send": "待买家寄回",
    "transit": "退回件在途", "received": "仓库已收货，待验收", "inspection": "验收争议待人工复核",
    "payment_missing": "待核实实付", "refund": "退款待财务审批",
    "resend": "待补寄", "replacement": "补寄在途，待确认收货",
    "closed": "换货已完成", "denied": "已结案，由客服说明",
}


def install(db):
    db.executescript(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))


def available(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='return_cases'").fetchone())


def clock(db):
    has_demo = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='goal_clock'").fetchone()
    row = db.execute("SELECT instant FROM goal_clock WHERE id=1").fetchone() if has_demo else None
    return row[0] if row else int(datetime.now(LOCAL_TIME).timestamp())


def day(instant):
    return datetime.fromtimestamp(instant, LOCAL_TIME).date()


def instant_text(instant):
    return datetime.fromtimestamp(instant, LOCAL_TIME).isoformat() if instant is not None else None


CHANGE_KIND = re.compile(r"^(?:请|麻烦)?(?:帮我)?改(?:成|为)(退货|换货)[。！! ]*$")


def declared(message):
    return bool(CHANGE_KIND.fullmatch(message.strip()) or (INTENT.search(message) and not NO_ACTION.search(message)))


def notice(db, customer, message, received_at=None, concise=False):
    order = ORDER.search(message)
    hint = order[0].upper() if order else None
    kind = "exchange" if "换" in message and "退" not in message else "return"
    special = message[:200] if re.search(r"取件|上门|今(?:天|晚).*寄|明早出差", message) else ""
    with db:
        begin_write(db)
        if hint and not db.execute("SELECT 1 FROM orders WHERE id=? AND customer=?", (hint, customer)).fetchone():
            raise ValueError(PRIVATE_ERROR)
        db.execute("""INSERT INTO return_notice VALUES (?,?,?,?,?) ON CONFLICT(customer) DO UPDATE SET
                      order_hint=coalesce(excluded.order_hint,return_notice.order_hint),
                      kind=excluded.kind,
                      special=CASE WHEN excluded.special!='' THEN excluded.special ELSE return_notice.special END,
                      notified_at=CASE WHEN excluded.order_hint IS NOT NULL AND return_notice.order_hint IS NOT NULL
                                     AND excluded.order_hint!=return_notice.order_hint THEN excluded.notified_at
                                     ELSE min(return_notice.notified_at,excluded.notified_at) END""",
                   (customer, hint, kind, clock(db) if received_at is None else received_at, special))
    if CHANGE_KIND.fullmatch(message.strip()):
        label = "换货" if kind == "exchange" else "退货"
        return f"已将办理意向改为{label}，尚未提交申请。请在「退换货办理」核对商品和数量。"
    if special:
        return "已登记时间和寄回需求。请在「退换货办理」确认商品。自行寄回可办理，取件由客服核实。"
    if concise or re.search(r"着急|急着|直接退|别劝|投诉", message):
        return "已登记申请时间。请在「退换货办理」确认商品和数量。"
    return "已登记您的办理时间。请在「退换货办理」选定商品和数量。质量问题可以直接描述，照片或视频可按需提供。"


def pending(db, customer):
    row = db.execute("SELECT order_hint,kind,special FROM return_notice WHERE customer=?", (customer,)).fetchone()
    return dict(row) if row else None


def lines(db, customer, order_id):
    rows = db.execute("""SELECT l.line_id,l.title,l.quantity,f.received_at,f.receipt_state,p.version,
                          l.line_id AS sku
                         FROM orders o JOIN order_lines l ON l.order_id=o.id
                         LEFT JOIN return_line_facts f ON f.order_id=l.order_id AND f.line_id=l.line_id
                         LEFT JOIN return_policy p ON p.sku=l.line_id
                         WHERE o.customer=? AND o.id=? ORDER BY l.line_id""", (customer, order_id)).fetchall()
    if not rows:
        raise ValueError(PRIVATE_ERROR)
    return [{**dict(row), "received_at": instant_text(row["received_at"])} for row in rows]


def order_list(db, customer):
    return [dict(row) for row in db.execute("""SELECT o.id,o.title FROM orders o JOIN portal_orders p ON p.order_id=o.id
                                              WHERE o.customer=? ORDER BY p.ordered_at DESC,o.id LIMIT 50""", (customer,))]


def activity(db, case, key, source, action, value=""):
    db.execute("INSERT INTO return_events(case_id,event_key,source,action,value,recorded_at) VALUES (?,?,?,?,?,?)",
               (case, key, source, action, value, clock(db)))


def case_row(db, case_id, customer=None):
    row = db.execute("""SELECT r.*,o.customer,l.title,t.status AS finance_status,g.amount AS refunded
                FROM return_cases r JOIN orders o ON o.id=r.order_id
                JOIN order_lines l ON l.order_id=r.order_id AND l.line_id=r.line_id
                LEFT JOIN tickets t ON t.id=r.ticket_id LEFT JOIN ledger g ON g.ticket=r.ticket_id
                WHERE r.id=? AND (? IS NULL OR o.customer=?)""", (case_id, customer, customer)).fetchone()
    if row is None:
        raise ValueError(PRIVATE_ERROR)
    return row


def view(db, row):
    label = ("模拟退款已登记" if row["refunded"] is not None else
             "财务已批准，待支付模拟器回执" if row["finance_status"] == "已批准" else
             "财务退回核实" if row["finance_status"] == REJECTED else STATES[row["status"]])
    fields = ("id", "order_id", "line_id", "title", "quantity", "kind", "basis", "description", "evidence",
              "special", "target_sku", "policy_version", "status", "reason", "address", "contact", "phone",
              "return_waybill", "replacement_waybill", "ticket_id", "refunded")
    events = db.execute("""SELECT source,action,recorded_at,CASE WHEN action='note' THEN value END AS note
                          FROM return_events WHERE case_id=? ORDER BY id""", (row["id"],))
    files = db.execute("SELECT id,name FROM return_evidence WHERE case_id=? ORDER BY id", (row["id"],))
    reason = ("支付模拟器已返回退款回执。" if row["refunded"] is not None else
              "财务已经批准，等待支付模拟器登记。" if row["finance_status"] == "已批准" else
              "财务退回核实，请联系售后跟进。" if row["finance_status"] == REJECTED else row["reason"])
    return {**{key: row[key] for key in fields}, "label": label, "reason": reason,
            "notified_at": instant_text(row["notified_at"]),
            "files": [dict(file) for file in files],
            "events": [{**dict(event), "recorded_at": instant_text(event["recorded_at"])} for event in events]}


def list_cases(db, customer=None):
    rows = db.execute("""SELECT r.id FROM return_cases r JOIN orders o ON o.id=r.order_id
                         WHERE (? IS NULL OR o.customer=?) ORDER BY r.id DESC LIMIT 100""", (customer, customer))
    return [view(db, case_row(db, row["id"], customer)) for row in rows]


def qualify(db, line, draft, now):
    if line["status"] == "已取消":
        raise ValueError("订单已取消，请查看原订单的退款进度。")
    if not line["received_at"] or line["receipt_state"] != "confirmed":
        return "manual", "签收时间或分包归属待核实，已保留申请时间。"
    elapsed = (day(now) - day(line["received_at"])).days
    if elapsed < 0 or not line["version"]:
        return "manual", "收货凭证或商品政策待核实。"
    if elapsed >= 15:
        return "manual", "已超过店铺自动办理期，客服可核实质量、保修或额外承诺。"
    if draft["basis"] == "quality" and not draft["description"]:
        return "manual", "请描述故障或破损现象，照片或视频可按需提供。"
    if draft["basis"] == "no_reason" and (elapsed > 7 or not line["no_reason"] or not draft["condition_ok"]):
        return "manual", "无理由办理条件待人工核实。"
    if draft["kind"] == "exchange":
        stock = replacement(db, line["shop"], draft["target_sku"])
        if not stock or stock["stock"] < draft["quantity"]:
            return "manual", "目标规格库存待核实，可请客服协助。"
    if draft["special"]:
        return "manual", "已登记特殊寄回需求，请客服确认可用安排。"
    return "review", "符合演示店铺办理条件，等待商家确认寄回信息。"


def replacement(db, shop, sku):
    if not sku or not db.execute("SELECT 1 FROM sqlite_master WHERE name='goal_products'").fetchone():
        return None
    return db.execute("SELECT * FROM goal_products WHERE sku=? AND shop=?", (sku, shop)).fetchone()


def submit(db, customer, request_id, order_id, line_id, draft):
    with db:
        begin_write(db)
        line = db.execute("""SELECT l.quantity,o.status,f.received_at,f.receipt_state,p.version,p.no_reason,p.shop
                       FROM orders o JOIN order_lines l ON l.order_id=o.id
                       LEFT JOIN return_line_facts f ON f.order_id=l.order_id AND f.line_id=l.line_id
                       LEFT JOIN return_policy p ON p.sku=l.line_id
                       WHERE o.customer=? AND o.id=? AND l.line_id=?""", (customer, order_id, line_id)).fetchone()
        if not line:
            raise ValueError(PRIVATE_ERROR)
        previous = db.execute("SELECT id,order_id,line_id FROM return_cases WHERE request_id=?", (request_id,)).fetchone()
        if previous:
            if (previous["order_id"], previous["line_id"]) != (order_id, line_id):
                raise ValueError("此确认已使用，请从商品页重新提交。")
            return view(db, case_row(db, previous["id"], customer))
        opened = db.execute("""SELECT id FROM return_cases WHERE order_id=? AND line_id=?
                   AND status NOT IN ('closed','denied')
                   AND NOT EXISTS (SELECT 1 FROM ledger WHERE ticket=return_cases.ticket_id)
                   AND NOT EXISTS (SELECT 1 FROM tickets WHERE id=return_cases.ticket_id AND status=?)
                   ORDER BY id DESC LIMIT 1""", (order_id, line_id, REJECTED)).fetchone()
        if opened:
            return view(db, case_row(db, opened["id"], customer))
        if draft["quantity"] > line["quantity"]:
            raise ValueError("申请数量不能超过购买数量。")
        pending_notice = db.execute("SELECT * FROM return_notice WHERE customer=?", (customer,)).fetchone()
        notice_matches = pending_notice and pending_notice["order_hint"] in (None, order_id) and pending_notice["kind"] == draft["kind"]
        notified = pending_notice["notified_at"] if notice_matches else clock(db)
        if notice_matches and pending_notice["special"] and not draft["special"]:
            draft = {**draft, "special": pending_notice["special"]}
        status, reason = qualify(db, line, draft, notified)
        claim = db.execute("""INSERT INTO return_cases(request_id,order_id,line_id,quantity,kind,basis,condition_ok,
                               description,evidence,special,target_sku,notified_at,policy_version,status,reason,shop)
                             VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                           (request_id, order_id, line_id, draft["quantity"], draft["kind"], draft["basis"],
                            draft["condition_ok"], draft["description"], draft["evidence"], draft["special"],
                            draft["target_sku"], notified, line["version"], status, reason, line["shop"])).lastrowid
        if notice_matches:
            db.execute("DELETE FROM return_notice WHERE customer=?", (customer,))
        activity(db, claim, "submit:" + request_id, "buyer", "申请已确认", status)
        return view(db, case_row(db, claim, customer))


def payment_terms(db, row):
    line = db.execute("""SELECT l.quantity,l.version,f.payment_cents,f.payment_ref
                         FROM order_lines l JOIN return_line_facts f USING(order_id,line_id)
                         WHERE l.order_id=? AND l.line_id=?""", (row["order_id"], row["line_id"])).fetchone()
    if not line or not line["payment_ref"] or not line["payment_cents"]:
        return None
    if db.execute("""SELECT 1 FROM tickets t JOIN ledger g ON g.ticket=t.id
                     WHERE t.order_id=? AND t.quantity IS NULL""", (row["order_id"],)).fetchone():
        return None
    other = db.execute("""SELECT coalesce(sum(t.quantity),0),coalesce(sum(t.amount_cents),0)
                      FROM tickets t LEFT JOIN ledger g ON g.ticket=t.id WHERE t.order_id=? AND t.line_id=?
                      AND t.id IS NOT ? AND (g.ticket IS NOT NULL OR t.status IN ('待人工复核','已批准'))""",
                       (row["order_id"], row["line_id"], row["ticket_id"])).fetchone()
    exchanged = db.execute("""SELECT coalesce(sum(quantity),0) FROM return_cases
                             WHERE order_id=? AND line_id=? AND id!=? AND kind='exchange'
                             AND status IN ('replacement','closed')""", (row["order_id"], row["line_id"], row["id"])).fetchone()[0]
    remaining_qty = line["quantity"] - other[0] - exchanged
    remaining_amount = line["payment_cents"] - other[1]
    if not (0 < row["quantity"] <= remaining_qty and remaining_amount > 0):
        return None
    amount = min(remaining_amount * row["quantity"] // remaining_qty,
                 (line["payment_cents"] * row["quantity"] // line["quantity"]) if exchanged else remaining_amount)
    return (line["version"], amount) if amount > 0 else None


def finance_return(db, ticket):
    if not available(db):
        return None
    link = db.execute("SELECT id FROM return_cases WHERE ticket_id=?", (ticket["id"],)).fetchone()
    if not link:
        return None
    row = case_row(db, link["id"])
    terms = payment_terms(db, row)
    if row["status"] != "refund" or terms != (ticket["line_version"], ticket["amount_cents"]):
        raise ValueError("仓库验收、支付流水或退款余额需要人工核实。")
    return f"{Decimal(terms[1]) / 100:.2f}"


def refund_ready(db, row):
    terms = payment_terms(db, row)
    if not terms:
        return "payment_missing", "待核实实付或剩余可退额度，可请客服跟进。"
    ticket = db.execute("""INSERT INTO tickets(order_id,reason,request_id,line_id,quantity,amount_cents,line_version)
                           VALUES (?,'退回品通过验收',?,?,?,?,?)""",
                        (row["order_id"], f"return:{row['id']}", row["line_id"], row["quantity"], terms[1], terms[0])).lastrowid
    db.execute("UPDATE return_cases SET ticket_id=? WHERE id=?", (ticket, row["id"]))
    return "refund", "仓库验收完成，等待财务批准及支付模拟器回执。"


def transition(db, case_id, key, actor, action, value="", customer=None):
    with db:
        begin_write(db)
        row = case_row(db, case_id, customer)
        old = db.execute("SELECT case_id,source,action,value FROM return_events WHERE event_key=?", (key,)).fetchone()
        if old:
            if tuple(old) != (case_id, actor, action, value):
                raise ValueError("已使用的回执编号不能绑定其他操作。")
            return view(db, row)
        current = row["status"]
        if actor == "buyer" and action == "ship" and current == "send":
            if not WAYBILL.fullmatch(value):
                raise ValueError("请填写有效的退回运单号。")
            db.execute("UPDATE return_cases SET return_waybill=? WHERE id=?", (value, case_id))
            status, reason = "transit", "已登记退回运单，等待仓库收货回执。"
        elif actor == "buyer" and action == "confirm_replacement" and current == "replacement":
            status, reason = "closed", "买家已确认收到补寄商品。"
        elif actor == "buyer" and action == "note" and value:
            status, reason = current, row["reason"]
        elif actor == "merchant" and action == "approve" and current in ("review", "manual"):
            address = db.execute("SELECT * FROM return_shop WHERE shop=?", (row["shop"],)).fetchone()
            if not address:
                status, reason = "manual", "退货地址待商家从店铺配置核实。"
            else:
                if current == "manual" and not value:
                    raise ValueError("请填写人工核实依据。")
                if row["kind"] == "exchange":
                    stock = replacement(db, row["shop"], row["target_sku"])
                    if not stock or stock["stock"] < row["quantity"]:
                        raise ValueError("目标规格库存不足，请联系买家确认其他安排。")
                db.execute("UPDATE return_cases SET address=?,contact=?,phone=? WHERE id=?",
                           (address["address"], address["contact"], address["phone"], case_id))
                status, reason = "send", "商家已确认，寄回后请填写运单。"
        elif actor == "warehouse" and action == "received" and current == "transit":
            status, reason = "received", "仓库已登记收货，等待验收结果。"
        elif actor == "warehouse" and action == "reject" and current == "received" and value:
            status, reason = "inspection", value
        elif actor == "warehouse" and action == "accept" and current in ("received", "inspection"):
            if row["kind"] == "exchange":
                status, reason = "resend", "仓库验收完成，等待补寄。"
            else:
                status, reason = refund_ready(db, row)
        elif actor == "finance" and action == "recheck_payment" and current == "payment_missing":
            status, reason = refund_ready(db, row)
        elif actor == "warehouse" and action == "resend" and current == "resend":
            if not WAYBILL.fullmatch(value):
                raise ValueError("请填写有效的补寄运单号。")
            stock = replacement(db, row["shop"], row["target_sku"])
            if not stock or stock["stock"] < row["quantity"]:
                raise ValueError("目标规格库存不足，待人工协调。")
            db.execute("UPDATE goal_products SET stock=stock-? WHERE sku=?", (row["quantity"], row["target_sku"]))
            db.execute("UPDATE return_cases SET replacement_waybill=? WHERE id=?", (value, case_id))
            status, reason = "replacement", "仓库已补寄，买家收货后可确认。"
        else:
            raise ValueError("当前阶段无法执行这项操作。")
        db.execute("UPDATE return_cases SET status=?,reason=? WHERE id=?", (status, reason, case_id))
        activity(db, case_id, key, actor, action, value)
        return view(db, case_row(db, case_id, customer))


def set_line_facts(db, order_id, line_id, received_at, state, receipt_ref, cents=None, payment_ref=None):
    with db:
        begin_write(db)
        db.execute("""INSERT INTO return_line_facts VALUES (?,?,?,?,?,?,?)
               ON CONFLICT(order_id,line_id) DO UPDATE SET received_at=excluded.received_at,
                   receipt_state=excluded.receipt_state,payment_cents=coalesce(excluded.payment_cents,payment_cents),
                   payment_ref=coalesce(excluded.payment_ref,payment_ref),receipt_ref=excluded.receipt_ref""",
                   (order_id, line_id, received_at, state, cents, payment_ref, receipt_ref))


def seed_cup_policy(db):
    db.execute("""INSERT OR IGNORE INTO return_shop VALUES
                  ('云栈模拟店','广东省广州市云栈模拟退货仓 A 区','模拟退货组','仅供本地演示')""")
    db.execute("""INSERT OR IGNORE INTO return_policy
                  SELECT sku,shop,'DEMO-RETURNS-1',1 FROM goal_products WHERE sku IN ('CUP-S','CUP-M','CUP-L')""")


def capture_payment(db, order_id, sku, amount, payment_ref):
    db.execute("""INSERT INTO return_line_facts(order_id,line_id,receipt_state,payment_cents,payment_ref)
                  VALUES (?,?,'unmapped',?,?)""", (order_id, sku, amount, payment_ref))


def capture_receipt(db, order_id, received_at, state, receipt_ref):
    db.execute("""UPDATE return_line_facts SET received_at=?,receipt_state=?,receipt_ref=?
                  WHERE order_id=? AND (SELECT count(*) FROM order_lines WHERE order_id=?)=1""",
               (received_at, state, receipt_ref, order_id, order_id))


def add_evidence(db, customer, claim, name, content_type, body):
    if content_type not in EVIDENCE_TYPES or not 0 < len(body) <= EVIDENCE_LIMIT:
        raise ValueError("请上传 8 MB 以内的照片、视频或 PDF。")
    if not name or len(name) > 150 or any(char in name for char in ("/", "\\", "\r", "\n")):
        raise ValueError("凭证文件名无效。")
    with db:
        begin_write(db)
        case_row(db, claim, customer)
        digest = hashlib.sha256(body).hexdigest()
        row = db.execute("SELECT id FROM return_evidence WHERE case_id=? AND digest=?", (claim, digest)).fetchone()
        if row is not None:
            return row["id"]
        if db.execute("SELECT count(*) FROM return_evidence WHERE case_id=?", (claim,)).fetchone()[0] >= 5:
            raise ValueError("每个申请最多上传 5 份凭证。")
        file_id = db.execute("INSERT INTO return_evidence(case_id,digest,name,content_type,body) VALUES (?,?,?,?,?)",
                             (claim, digest, name, content_type, body)).lastrowid
        activity(db, claim, f"file:{file_id}", "buyer", "已添加凭证")
        return file_id


def evidence(db, customer, file_id):
    row = db.execute("SELECT case_id,name,body FROM return_evidence WHERE id=?", (file_id,)).fetchone()
    if row is None:
        raise ValueError(PRIVATE_ERROR)
    case_row(db, row["case_id"], customer)
    return row


def record_complaint(db, customer, order_id):
    with db:
        db.execute("""INSERT OR IGNORE INTO return_interaction(customer,order_id,action,recorded_at)
                      SELECT customer,id,'complaint',? FROM orders WHERE id=? AND customer=?""",
                   (clock(db), order_id, customer))


def metrics(db):
    signals = dict(db.execute("SELECT action,count(*) FROM return_interaction GROUP BY action"))
    accepted, eligible = db.execute("""SELECT count(CASE WHEN r.address IS NOT NULL THEN 1 END),count(*)
        FROM return_events e JOIN return_cases r ON r.id=e.case_id
        WHERE e.action='申请已确认' AND e.value='review'""").fetchone()
    cases = db.execute("SELECT count(*) FROM return_cases").fetchone()[0]
    interactions = db.execute("SELECT count(*) FROM return_events WHERE source='buyer'").fetchone()[0]
    repeated = db.execute("""SELECT coalesce(sum(n-1),0) FROM (
        SELECT count(*) n FROM return_cases GROUP BY order_id,line_id
    )""").fetchone()[0]
    orders = db.execute("""SELECT count(*) FROM (SELECT order_id FROM return_cases
              UNION SELECT order_id FROM return_interaction WHERE action='complaint')""").fetchone()[0]
    return {"alternatives": {"accepted": signals.get("alternative_accepted", 0),
                             "offered": signals.get("alternative_offered", 0)},
            "eligible": {"accepted": accepted, "total": eligible}, "buyer_actions": {"count": interactions, "cases": cases},
            "complaints": {"orders_with_complaints": signals.get("complaint", 0), "orders": orders},
            "reapplications": {"count": repeated, "cases": cases}}


def alternative_reply(db, customer, order_id, message):
    accepted = "接受换货建议" in message
    if not order_id or not (accepted or re.search(r"容量不合适|容量太大|杯子太大", message)):
        return None
    with db:
        begin_write(db)
        own = db.execute("""SELECT f.received_at FROM orders o JOIN return_line_facts f ON o.id=f.order_id
                            WHERE o.id=? AND o.customer=? AND f.line_id='CUP-L' AND f.receipt_state='confirmed'""",
                         (order_id, customer)).fetchone()
        if not own:
            return None
        offered = db.execute("""SELECT 1 FROM return_interaction WHERE customer=? AND order_id=?
                                AND action='alternative_offered'""", (customer, order_id)).fetchone()
        stock = replacement(db, "云栈模拟店", "CUP-S")
        if accepted and offered:
            db.execute("INSERT OR IGNORE INTO return_interaction(customer,order_id,action,recorded_at) VALUES (?,?,'alternative_accepted',?)",
                       (customer, order_id, clock(db)))
        elif (not accepted and not offered and stock and stock["stock"] and own["received_at"] is not None
              and 0 <= (day(clock(db)) - day(own["received_at"])).days <= 7):
            db.execute("INSERT INTO return_interaction(customer,order_id,action,recorded_at) VALUES (?,?,'alternative_offered',?)",
                       (customer, order_id, clock(db)))
            return "有货的轻便款 CUP-S 可以作为换货备选。想继续换货可回复「接受换货建议」，也可以直接办理退货。"
        else:
            return None
    notice(db, customer, f"申请换货 {order_id}")
    return "已记录您主动选择换货。请在「退换货办理」确认想换的规格和数量。"
