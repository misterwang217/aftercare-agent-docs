"""中文电商售后 Agent。Python 3.10+，仅使用标准库。"""
import argparse
import phase1
import hashlib
import http.client
import json
import os
import re
import sqlite3
import ssl
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path
from threading import RLock
from time import sleep
from urllib.parse import urlsplit
from uuid import uuid4
from contextlib import closing

import partial_returns as partial
import logistics
import catalog


CURRENCY = "CNY"
PENDING_REVIEW = "待人工复核"
APPROVED = "已批准"
REFUND_RECORDED = "模拟退款已登记"


def setup(db):
    db.row_factory = sqlite3.Row
    db.executescript(f"""
    CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY, customer TEXT NOT NULL,
        title TEXT, status TEXT, shipping TEXT, carrier TEXT, paid TEXT);
    CREATE TABLE IF NOT EXISTS tickets({partial.TICKETS_SCHEMA});
    CREATE TABLE IF NOT EXISTS ledger(ticket INTEGER PRIMARY KEY, amount TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS refund_approvals(
        ticket INTEGER PRIMARY KEY, amount TEXT NOT NULL, currency TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS cases(id TEXT PRIMARY KEY, snapshot TEXT, order_id TEXT, customer TEXT, first_query TEXT);
    {partial.SCHEMA}
    {logistics.SCHEMA}
    {catalog.SCHEMA}
    """)
    partial.migrate_tickets(db)


def migrate_copy(source, target):
    source, target = Path(source).resolve(), Path(target).resolve()
    # The legacy database remains the rollback point.
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as original:
        with target.open("xb"):
            pass
        try:
            with closing(sqlite3.connect(target)) as destination:
                original.backup(destination)
                setup(destination)
                if destination.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise ValueError("迁移副本未通过 SQLite 完整性检查")
        except Exception:
            target.unlink(missing_ok=True)
            raise


def load_file(folder, name):
    paths = [p for p in folder.rglob(name) if p.is_file()]
    paths += [p for p in folder.rglob(name + ".txt") if p.is_file()]
    if len(paths) != 1:
        raise ValueError(f"{name} 应有一个匹配文件，实际 {len(paths)} 个")
    data = paths[0].read_bytes()
    text = data.decode("utf-8-sig")
    print(name, len(data), "bytes", hashlib.sha256(data).hexdigest())
    if name.startswith("eval_gt"):
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    return json.loads(text)


def import_data(db, folder):
    if db.execute("SELECT count(*) FROM orders").fetchone()[0]:
        raise ValueError("请指定一个新的 SQLite 文件，以保留现有订单和工单")
    orders = load_file(folder, "order_database.json")
    shipping = load_file(folder, "logistics_database.json")
    cases = load_file(folder, "eval_gt_a.json") + load_file(folder, "eval_gt_l.json")
    owners, links = {}, {}
    for c in cases:
        ref = c["database"]
        oid, uid, lid = (str(ref.get(k) or "") for k in ("order_id", "user_id", "logistics_id"))
        if oid and uid:
            owners.setdefault(oid, set()).add(uid)
        if oid and lid and str(shipping.get(lid, {}).get("order_id", "")) == oid:
            links.setdefault(oid, set()).add(lid)
    imported = 0
    with db:
        for c in cases:
            ref = c["database"]
            oid, uid = str(ref.get("order_id") or ""), str(ref.get("user_id") or "")
            o = orders.get(oid)
            if not o or str(o.get("order_id")) != oid or not uid or owners.get(oid) != {uid}:
                continue
            if o.get("user_id") and str(o["user_id"]) != uid:
                continue
            if ref.get("item_id") and o.get("item_id") and str(ref["item_id"]) != str(o["item_id"]):
                continue
            lids = links.get(oid, set())
            l = shipping[next(iter(lids))] if len(lids) == 1 else {}
            db.execute("INSERT OR IGNORE INTO orders VALUES(?,?,?,?,?,?,?)",
                       (oid, uid, o.get("item_title"), o.get("order_state"),
                        l.get("logistics_state"), l.get("courier_brand"), o.get("payment_fee")))
            db.execute("INSERT INTO cases VALUES(?,?,?,?,?)", (c["task_id"], c.get("snapshot_id"),
                       oid, uid, c.get("first_query")))
            imported += 1
        if not imported:
            raise ValueError("没有可确认归属的订单，导入已回滚")
    print(f"已导入 {imported}/{len(cases)} 个有订单关联的任务。运行 cases 查看可选会话。")


def demo(db):
    rows = [("T101","demo","咖啡杯","待发货",None,None,"39.90"),
            ("T102","demo","背包","已发货","运输中","示例快递","129.00"),
            ("T201","other","文具","已发货","已签收","示例快递","12.00")]
    with db:
        db.executemany("INSERT OR IGNORE INTO orders VALUES(?,?,?,?,?,?,?)", rows)


@dataclass(frozen=True)
class Draft:
    id: str
    order_id: str
    reason: str
    line_id: str | None = None
    quantity: int | None = None
    amount_cents: int | None = None
    line_version: int | None = None


def ticket_receipt(row):
    receipt = {key: row[key] for key in ("id", "order_id", "reason", "status")}
    if row["quantity"] is not None:
        receipt.update(line_id=row["line_id"], quantity=row["quantity"], amount_cents=row["amount_cents"])
    if "amount" in row.keys() and row["status"] == REFUND_RECORDED and row["amount"] is not None:
        receipt.update(refund_amount=row["amount"], refund_currency=CURRENCY)
    return receipt


class Session:
    """Business tools for an identity supplied by the caller's session."""

    def __init__(self, db, customer):
        self.db = db
        self._customer = customer
        self.selected_order = None
        self.pending = None
        self._confirmed = {}

    def owned(self, oid):
        row = self.db.execute("SELECT * FROM orders WHERE id=? AND customer=?", (oid,self._customer)).fetchone()
        if not row:
            raise ValueError("当前客户没有这笔可查询订单")
        return row

    def call(self, name, args):
        if name == "list_products":
            return catalog.list_products(self.db)
        if name == "compare_products":
            return catalog.compare(self.db, args.get("first"), args.get("second"))
        if name == "list_orders":
            rows = self.db.execute("SELECT id,title,status FROM orders WHERE customer=? ORDER BY id", (self._customer,))
            return [dict(r) for r in rows]
        if name == "policy":
            return {"version":"DEMO-1","text":"客户可询问进度并申请售后。是否可退款及金额需结合商品、履约事实和人工复核；提交申请前须确认订单。部分退货按商品行、数量和核实的实付分摊处理，资料不足转人工。物流缺失时不承诺到达时间。"}
        if name == "search_orders":
            filters = args.copy()
            if "period" in filters:
                if filters.pop("period") != "last_month" or {"start_date", "end_date"} & filters.keys():
                    raise ValueError("请指定上个月，或提供日期范围")
                start, end = partial.last_month()
                filters.update(start_date=start.isoformat(), end_date=end.isoformat())
            return partial.search(self.db, self._customer, filters)
        if name not in ("lookup", "progress", "draft_ticket", "draft_partial_return", "shipment_timeline"):
            raise ValueError("未知工具")
        oid = args.get("order_id")
        order = self.owned(oid)
        if name in ("draft_ticket", "draft_partial_return"):
            if order["status"] == "已取消":
                raise ValueError("订单已取消，请先查询已有退款申请的进度")
            reason = args.get("reason")
            if not isinstance(reason, str) or not reason.strip():
                raise ValueError("需要售后原因")
            self.selected_order = oid
            if name == "draft_partial_return":
                quantity = args.get("quantity")
                line, version, cents = partial.quote(self.db, order, args.get("line_id"), quantity, payable_amount)
                self.pending = Draft(uuid4().hex, oid, reason.strip()[:300], line, quantity, cents, version)
                return {"status": "待客户确认", "order_id": oid, "line_id": line,
                        "quantity": quantity, "amount_cents": cents,
                        "review_required": cents is None}
            if partial.order_lines(self.db, oid) or self.db.execute(
                "SELECT 1 FROM tickets WHERE order_id=? AND quantity IS NOT NULL AND status NOT IN (?,?)",
                (oid, partial.REJECTED, partial.WITHDRAWN),
            ).fetchone():
                raise ValueError("请按商品行和数量提交退货申请")
            self.pending = Draft(uuid4().hex, oid, reason.strip()[:300])
            return {"status":"待客户确认","order_id":oid}
        if name == "progress":
            rows = self.db.execute(
                """SELECT t.*,l.amount FROM tickets t LEFT JOIN ledger l ON l.ticket=t.id
                   WHERE t.order_id=? ORDER BY t.id DESC""",
                (oid,),
            ).fetchall()
            if not rows:
                return {"order_id": oid, "status": "暂无售后工单"}
            receipt = ticket_receipt(rows[0])
            if len(rows) > 1:
                receipt["applications"] = [ticket_receipt(row) for row in rows]
            return receipt
        if self.selected_order != oid:
            self.pending = None
        self.selected_order = oid
        if name == "shipment_timeline":
            return logistics.view(self.db, oid) or {
                "order_id": oid, "status": order["shipping"] or "暂无物流更新", "carrier": order["carrier"],
                "can_report": False, "can_confirm": False,
            }
        result = {k: order[k] for k in ("id", "title", "status", "shipping", "carrier", "paid")}
        lines = partial.order_lines(self.db, oid)
        if lines:
            result["lines"] = lines
        return result

    def update_delivery_dispute(self, order_id, *, confirm):
        self.owned(order_id)
        return logistics.update_dispute(self.db, order_id, confirm=confirm)

    def require_draft(self, draft_id):
        if self.pending is None or self.pending.id != draft_id:
            raise ValueError("该草稿已失效，请以当前草稿为准")
        return self.pending

    def cancel(self, draft_id):
        self.require_draft(draft_id)
        self.pending = None

    def withdraw(self, ticket_id):
        with self.db:
            partial.begin_write(self.db)
            row = self.db.execute(
                "SELECT t.* FROM tickets t JOIN orders o ON t.order_id=o.id WHERE t.id=? AND o.customer=?",
                (ticket_id, self._customer),
            ).fetchone()
            if row is None or row["quantity"] is None:
                raise ValueError("未找到本人可撤销的部分退货申请")
            if row["status"] not in (PENDING_REVIEW, APPROVED, partial.MANUAL, partial.WITHDRAWN):
                raise ValueError("该申请已结束，无法撤销")
            if self.db.execute("SELECT 1 FROM ledger WHERE ticket=?", (ticket_id,)).fetchone():
                raise ValueError("已登记退款，无法撤销")
            self.db.execute("UPDATE tickets SET status=? WHERE id=?", (partial.WITHDRAWN, ticket_id))
        return {**ticket_receipt(row), "status": partial.WITHDRAWN}

    def confirm(self, draft_id):
        if not isinstance(draft_id, str):
            raise ValueError("请提供有效的草稿编号")
        if draft_id in self._confirmed:
            receipt = self._confirmed[draft_id]
            self.owned(receipt["order_id"])
            return receipt.copy()
        with self.db:
            partial.begin_write(self.db)
            row = self.db.execute(
                "SELECT t.* FROM tickets t JOIN orders o ON t.order_id=o.id WHERE request_id=? AND o.customer=?",
                (draft_id, self._customer),
            ).fetchone()
            if row is None:
                draft = self.require_draft(draft_id)
                order = self.owned(draft.order_id)
                if order["status"] == "已取消":
                    raise ValueError("订单已取消，请先查询已有退款申请的进度")
                if draft.quantity is None:
                    if partial.order_lines(self.db, draft.order_id) or self.db.execute(
                        "SELECT 1 FROM tickets WHERE order_id=? AND quantity IS NOT NULL AND status NOT IN (?,?)",
                        (draft.order_id, partial.REJECTED, partial.WITHDRAWN),
                    ).fetchone():
                        raise ValueError("请按商品行和数量提交退货申请")
                    self.db.execute(
                        "INSERT OR IGNORE INTO tickets(order_id,reason) VALUES (?,?)", (draft.order_id, draft.reason)
                    )
                    row = self.db.execute(
                        "SELECT * FROM tickets WHERE order_id=? AND quantity IS NULL", (draft.order_id,)
                    ).fetchone()
                else:
                    terms = partial.quote(self.db, order, draft.line_id, draft.quantity, payable_amount)
                    if terms != (draft.line_id, draft.line_version, draft.amount_cents):
                        raise ValueError("商品、实付或可退额度已变化，请重新起草确认")
                    cursor = self.db.execute(
                        """INSERT INTO tickets(order_id,reason,status,request_id,line_id,quantity,amount_cents,line_version)
                           VALUES (?,?,?,?,?,?,?,?)""",
                        (draft.order_id, draft.reason, partial.MANUAL if draft.amount_cents is None else PENDING_REVIEW,
                         draft.id, draft.line_id, draft.quantity, draft.amount_cents, draft.line_version),
                    )
                    row = self.db.execute("SELECT * FROM tickets WHERE id=?", (cursor.lastrowid,)).fetchone()
        receipt = ticket_receipt(row)
        self._confirmed[draft_id] = receipt
        if self.pending and self.pending.id == draft_id:
            self.pending = None
        return receipt.copy()


def payable_amount(value):
    """Check the single-currency demo data without rounding or conversion."""
    match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*元?", str(value).strip())
    if not match:
        raise ValueError("实付金额或币种需要人工核实")
    amount = Decimal(match[1])
    cents = format(amount, ".2f")
    if amount <= 0 or Decimal(cents) != amount:
        raise ValueError("实付金额需要人工核实")
    return cents


def read_merchant_summary(database, shop_id):
    uri = Path(database).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        return catalog.merchant_summary(db, shop_id, payable_amount)


def finance(db, action, ticket):
    records = """
        SELECT t.id,t.order_id,t.status,o.paid,a.amount AS approved_amount,
               a.currency AS approval_currency,l.amount AS refund_amount,
               t.line_id,t.quantity,t.amount_cents,t.line_version
        FROM tickets t JOIN orders o ON o.id=t.order_id
        LEFT JOIN refund_approvals a ON a.ticket=t.id
        LEFT JOIN ledger l ON l.ticket=t.id
        """
    if action == "report":
        return [{key: row[key] for key in row.keys() if key != "line_version"
                 and (row["quantity"] is not None or key not in ("line_id", "quantity", "amount_cents"))}
                for row in db.execute(records + "ORDER BY t.id")]
    if action not in ("approve", "refund", "reject"):
        raise ValueError("未知财务操作")
    with db:
        partial.begin_write(db)
        row = db.execute(records + "WHERE t.id=?", (ticket,)).fetchone()
        if not row:
            raise ValueError("未找到工单")
        status = row["status"]
        recorded_amount = row["refund_amount"]
        if (status == REFUND_RECORDED) != (recorded_amount is not None):
            raise ValueError("工单与退款账本状态不一致，请人工核实")
        if action == "reject":
            if status not in (PENDING_REVIEW, APPROVED, partial.MANUAL, partial.REJECTED):
                raise ValueError("该申请已结束，无法拒绝")
            db.execute("UPDATE tickets SET status=? WHERE id=?", (partial.REJECTED, ticket))
            return {"ticket": ticket, "order_id": row["order_id"], "status": partial.REJECTED}
        if recorded_amount is not None:
            return {"ticket": ticket, "order_id": row["order_id"], "status": status,
                    "amount": recorded_amount, "currency": CURRENCY}
        if status == partial.MANUAL:
            raise ValueError("实付、分摊或历史退款资料不足，须人工核实")
        if status not in (PENDING_REVIEW, APPROVED):
            raise ValueError("工单状态需要人工核实")
        if action == "refund" and status != APPROVED:
            raise ValueError("工单尚未批准")

        from return_service import finance_return

        claim_amount = finance_return(db, row)
        if claim_amount is not None:
            amount = claim_amount
        elif row["quantity"] is None:
            amount = payable_amount(row["paid"])
            if row["amount_cents"] is not None and Decimal(amount) * 100 != row["amount_cents"]:
                raise ValueError("原单实付与取消确认金额不符，请人工核实")
        else:
            order = db.execute("SELECT * FROM orders WHERE id=?", (row["order_id"],)).fetchone()
            amount = partial.verify_refundable(db, row, order, payable_amount)
        if row["approved_amount"] is None:
            # Older databases stored approval only in the ticket status.
            db.execute("INSERT INTO refund_approvals VALUES (?,?,?)", (ticket, amount, CURRENCY))
        elif (row["approved_amount"], row["approval_currency"]) != (amount, CURRENCY):
            raise ValueError("原单实付与已批准金额不符，请人工核实")

        if action == "refund":
            db.execute("INSERT INTO ledger(ticket,amount) VALUES (?,?)", (ticket, amount))
            status = REFUND_RECORDED
        else:
            status = APPROVED
        db.execute("UPDATE tickets SET status=? WHERE id=?", (status, ticket))
    return {"ticket": ticket, "order_id": row["order_id"], "status": status,
            "amount": amount, "currency": CURRENCY}


TOOLS = {
    "list_products": ("列出当前可查询的商品名称与编号", ()),
    "compare_products": ("按商品编号对比两款商品的目录规格和有出处的店铺政策", ("first", "second")),
    "list_orders": ("查本会话客户的订单摘要", ()),
    "search_orders": ("按日期、品牌、品类、购入数量筛选本人订单，可用 period=last_month", ()),
    "lookup": ("核实指定订单和物流，并记住所选订单", ("order_id",)),
    "policy": ("读取本地模拟售后规则", ()),
    "progress": ("查询工单与退款进度", ("order_id",)),
    "shipment_timeline": ("查询本人订单的物流时间线、停滞跟进、签收争议及可用操作", ("order_id",)),
    "draft_ticket": ("为客户已选订单和明确的申请原因建立待确认草稿", ("order_id", "reason")),
    "draft_partial_return": ("为本人指定商品行和退货件数建立草稿，由系统核算金额，资料不足转人工",
                             ("order_id", "quantity", "reason")),
}
OPTIONAL_PARAMETERS = {
    "search_orders": ("period", "start_date", "end_date", "brand", "category", "quantity"),
    "draft_partial_return": ("line_id",),
}
SYSTEM_PROMPT = (
    "你是中文售后客服。订单、物流、政策与工单状态须查工具，只能引用实际回执中的事实。"
    "商品对比先用 list_products 核对名称和编号，再用 compare_products 比较两款指定商品。"
    "商品回执中的规格与政策各有来源，目录缺项说明待核实，不能套用另一商品的政策。"
    "客户询问本人订单但未指明是哪单时，先调用 list_orders 核对本人订单，无需再次征求同意。"
    "只有一笔且客户未指定另一笔订单或不符商品时，直接沿用这唯一订单；多笔无法区分时才请客户选择。"
    "后续追问沿用已选订单，客户明确换单才切换。"
    "客户问退款、退货、换货或换色的条件，或因商品问题咨询怎么办时，直接调用 policy，"
    "无需另行询问是否要查政策。根据回执说明申请及人工复核条件，未提供的细则待核实。"
    "客户问订单是否有运费险，也先查 policy 和可查的本人订单。回执未提供投保、赔付或运费细则时，"
    "明确说明待核实，不能以提供单号作为确认投保的前提，也不能承诺查到投保。"
    "客户明确要求申请售后且订单和原因齐备时，本轮直接调用 draft_ticket 起草，无需再询问是否起草；"
    "如果先前已经提出申请，下一轮补充或修订原因后接着起草。普通售后草稿无需先确定退货或换货类型。"
    "填写 reason 时保留客户最新给出的原因原文或连续原话片段，省去称呼和提交请求，不替换商品或原因措辞。"
    "按购入时间、品牌、品类或购入件数查订单时调用 search_orders，上个月用 period=last_month。"
    "多个候选先核对订单和商品行，确认退货件数后用 draft_partial_return，金额只能使用回执；"
    "用户未说明退货原因时可用其原意，例如“客户申请退货”，不要补造质量问题。"
    "缺订单或原因时才追问。客户问有无工单、工单进度或退款状态时调用 progress 核对。"
    "查询发货、到货或承运商时调用 lookup。客户问到某笔订单的取消、改址或指定、更换快递时，"
    "即使该操作不可办，也先核对这笔订单。未给单号时先用 list_orders，只有一笔符合描述就直接用 lookup。"
    "答复先说明 lookup 查到的物流状态，再说明操作范围。仅有 list_orders 的摘要不足以核实物流。"
    "查物流跟进或签收争议时调用 shipment_timeline。仅当 can_report=true 才引导点击报告未收到，"
    "仅当 can_confirm=true 才引导点击确认已取回。没有对应标记时，说明可通过有权限渠道核实。"
    "物流停滞待办由巡查自动生成，聊天中不能登记或承诺手动登记跟进、催促或安排发货。"
    "取消订单、改地址、指定承运商和直接换货没有操作入口，"
    "说明能力范围并建议通过有权限的渠道核实，不将此类请求自动视为售后申请，"
    "也不从物流状态推断具体的拦截、拒收或退回方案。"
    "是否有草稿、工单和退款，以系统操作回执为准。草稿创建后引导客户使用系统的独立确认操作。"
    "聊天文字不能确认、取消草稿或办理退款，请勿让客户通过回复普通消息提交。"
    "缺少事实时说明待核实，不承诺退款、时效、到账或工具没有支持的操作。"
)
MAX_MODEL_ROUNDS = 6
MAX_TOOL_CALLS = 12

CURRENT_ORDER = r"(?:这(?:个|笔)?订单|这(?:笔)?单)"
CANCEL_QUESTION = re.compile(
    rf"(?:请问\s*)?(?:{CURRENT_ORDER}(?:还)?(?:能不能|可不可以|可以|能否|能)取消(?:吗)?"
    rf"|(?:能否|可以|能)?(?:帮我|给我)?取消(?:一下)?{CURRENT_ORDER}(?:吗)?"
    rf"|(?:我想|我要)取消{CURRENT_ORDER})[。！!？?]*"
)
DRAFT_REQUEST = re.compile(r"(?:我想|我要|请帮我|帮我|请)(?:(?:给|为|对)(?P<target>[^，,。！？?]{1,28}))?申请售后")
STATED_REASON = re.compile(r"(?:原因(?:是|为)?|因为)[：:\s]*(?P<reason>.+)")
PRODUCT_ISSUE = re.compile(r"不合适|不对|坏了|破损|开线|漏水|卡住|太[小大紧松粗细长短]|装不上")
LOGISTICS_REASON = re.compile(
    r"(?:物流|快递)(?:状态|信息)?(?:已经|已)?(?:[一二两三四五六七八九十几多\d]+天)?"
    r"(?:一直|都|还)?(?:没有|没|未)(?:更新|变化)(?:了)?"
    r"(?:[，,](?:我希望|希望|请)人工核实)?"
)


def explicit_draft_request(message):
    if "?" in message or "？" in message:
        return None
    clauses = [part.strip() for part in re.split(r"[，,。！!；;]", message) if part.strip()]
    if clauses and clauses[0] in ("你好", "您好"):
        clauses.pop(0)
    if len(clauses) != 2:
        return None
    request = DRAFT_REQUEST.fullmatch(clauses[0])
    reason = STATED_REASON.fullmatch(clauses[1])
    if request and reason:
        return request["target"], reason["reason"].strip()
    request = DRAFT_REQUEST.fullmatch(clauses[1])
    if (request and PRODUCT_ISSUE.search(clauses[0]) and
            not clauses[0].startswith(("如果", "假如", "比如", "举例", "先不", "暂时", "不用", "不要"))):
        return request["target"], clauses[0]
    return None


def schemas():
    return [{
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": {key: {"type": "integer" if key == "quantity" else "string"}
                               for key in (*keys, *OPTIONAL_PARAMETERS.get(name, ()))},
                "required": list(keys),
                "additionalProperties": False,
            },
        },
    } for name, (description, keys) in TOOLS.items()]


def transient_model_error(error):
    if isinstance(error, urllib.error.HTTPError):
        return error.code in (500, 502, 503, 504)
    if isinstance(error, urllib.error.URLError):
        error = error.reason
    return isinstance(error, (TimeoutError, ConnectionError, FileNotFoundError, http.client.IncompleteRead, ssl.SSLEOFError))


def model_completion_from_env(*, retry_transient=False, base_url=None, model=None):
    key = os.environ.get("OPENAI_API_KEY")
    model = model or os.environ.get("OPENAI_MODEL")
    deepseek_key = os.environ.get("DEEPSEEK_API_KEY")
    base_url = base_url or os.environ.get("OPENAI_BASE_URL") or (
        "https://api.deepseek.com" if deepseek_key and not key else "https://api.openai.com/v1"
    )
    parsed_url = urlsplit(base_url)
    deepseek = parsed_url.scheme == "https" and parsed_url.hostname == "api.deepseek.com"
    if deepseek:
        key = deepseek_key or key
        model = model or "deepseek-flash"
        if not key:
            raise ValueError("请在本机环境中设置 DEEPSEEK_API_KEY")
    if not key or not model:
        raise ValueError("请在本机环境中设置 OPENAI_API_KEY 和 OPENAI_MODEL")
    endpoint = base_url.rstrip("/") + "/chat/completions"

    def request_once(messages, tools, *, tool_choice=None):
        payload = {"model": model, "messages": messages, "tools": tools}
        if tool_choice is not None:
            payload["tool_choice"] = tool_choice
        if deepseek:
            payload["thinking"] = {"type": "disabled"}
        req = urllib.request.Request(
            endpoint, json.dumps(payload).encode(),
            {"Content-Type": "application/json", "Authorization": "Bearer " + key},
        )
        try:
            with phase1.attempt(model, messages, tools, native=True) as trace:
                with urllib.request.urlopen(req, timeout=45) as response:
                    result = json.load(response)
                    trace["usage"] = result.get("usage")
                    return result["choices"][0]["message"]
        except http.client.HTTPException as error:
            raise urllib.error.URLError(error) from error

    request_once._per_attempt = True
    if not retry_transient:
        return request_once

    def complete(messages, tools, *, tool_choice=None):
        try:
            return request_once(messages, tools, tool_choice=tool_choice)
        except OSError as error:
            if not transient_model_error(error):
                raise
        sleep(1)
        return request_once(messages, tools, tool_choice=tool_choice)

    complete._per_attempt = True
    return complete


def parse_tool_calls(calls):
    if not isinstance(calls, list):
        raise ValueError("模型工具调用格式无效")
    parsed = []
    for call in calls:
        if not isinstance(call, dict) or call.get("type", "function") != "function":
            raise ValueError("模型工具调用格式无效")
        call_id, fn = call.get("id"), call.get("function")
        if not isinstance(call_id, str) or not call_id or not isinstance(fn, dict):
            raise ValueError("模型工具调用标识无效")
        name, raw_args = fn.get("name"), fn.get("arguments")
        if not isinstance(name, str) or not isinstance(raw_args, str):
            raise ValueError("模型工具名称或参数格式无效")
        parsed.append({"id": call_id, "type": "function", "function": {"name": name, "arguments": raw_args}})
    return parsed


class Conversation:
    """One trusted customer session, shared by the CLI and future HTTP handlers."""

    def __init__(self, session, complete):
        self._session = session
        self._complete = complete
        self._history = []
        self._awaiting_reason_order = None
        self._lock = RLock()

    @property
    def draft(self):
        with self._lock:
            pending = self._session.pending
            return asdict(pending) if pending else None

    def _result(self, status, message, receipts):
        return {
            "status": status,
            "message": message,
            "receipts": receipts,
            "selected_order": self._session.selected_order,
            "draft": self.draft,
        }

    def _record_action(self, message, label, result):
        self._awaiting_reason_order = None
        self._history.extend([
            {"role": "user", "content": message},
            {"role": "assistant", "content": label + json.dumps(result, ensure_ascii=False)},
        ])

    def select_order(self, order_id):
        with self._lock:
            result = self._session.call("lookup", {"order_id": order_id})
            self._record_action(f"我选择订单 {order_id}", "系统查单回执 ", result)
            return self._result("ok", "已选择订单", [{"tool": "lookup", "result": result}])

    def check_progress(self, order_id):
        with self._lock:
            receipt = self._session.call("progress", {"order_id": order_id})
            self._record_action(f"查询订单 {order_id} 的售后进度", "系统工单回执 ", receipt)
            return receipt

    def check_shipment(self, order_id):
        with self._lock:
            receipt = self._session.call("shipment_timeline", {"order_id": order_id})
            self._record_action("查询物流进度", "系统物流回执 ", receipt)
            return receipt

    def compare_products(self, first, second):
        with self._lock:
            receipt = self._session.call("compare_products", {"first": first, "second": second})
            self._record_action("比较选定的两款商品", "系统商品回执 ", receipt)
            return receipt

    def update_delivery_dispute(self, order_id, *, confirm):
        with self._lock:
            receipt = self._session.update_delivery_dispute(order_id, confirm=confirm)
            message = "确认已取回包裹" if confirm else "报告签收后未收到包裹"
            self._record_action(message, "系统签收争议回执 ", receipt)
            return receipt

    def cancel(self, draft_id):
        with self._lock:
            self._session.cancel(draft_id)
            self._record_action("取消待确认草稿", "系统操作回执 ", "已取消")

    def revise_partial(self, draft_id, quantity):
        with self._lock:
            draft = self._session.require_draft(draft_id)
            if draft.quantity is None:
                raise ValueError("该草稿没有可调整的退货件数")
            result = self._session.call("draft_partial_return", {
                "order_id": draft.order_id, "line_id": draft.line_id,
                "reason": draft.reason, "quantity": quantity,
            })
            self._record_action(f"调整退货件数为 {quantity} 件", "系统重新核算 ", result)
            return result

    def withdraw(self, ticket_id):
        with self._lock:
            receipt = self._session.withdraw(ticket_id)
            self._record_action(f"我撤销申请 {ticket_id}", "系统操作回执 ", receipt)
            return receipt

    def confirm(self, draft_id):
        with self._lock:
            pending = self._session.pending
            receipt = self._session.confirm(draft_id)
            if pending and pending.id == draft_id:
                self._record_action(f"我确认提交订单 {receipt['order_id']} 的售后申请", "系统工单回执 ", receipt)
            return receipt

    def _call_tool(self, call):
        name = call["function"]["name"]
        try:
            if name not in TOOLS:
                raise ValueError("未知工具")
            args = json.loads(call["function"]["arguments"])
            required = TOOLS[name][1]
            optional = OPTIONAL_PARAMETERS.get(name, ())
            if not isinstance(args, dict) or not set(required) <= args.keys() <= set((*required, *optional)) or any(
                (type(value) is not int or value < 1) if key == "quantity"
                else (not isinstance(value, str) or not value.strip())
                for key, value in args.items()
            ):
                raise ValueError("工具参数不符合要求")
            result = self._session.call(name, args)
        except (ValueError, TypeError) as error:
            result = {"error": str(error)}
        return {"call_id": call["id"], "tool": name, "result": result}

    def run_turn(self, message):
        if not isinstance(message, str) or not message.strip():
            raise ValueError("请输入客户消息")
        with self._lock:
            # A new customer turn supersedes any unconfirmed draft, even if the model fails.
            self._session.pending = None
            previous_order = self._session.selected_order
            awaiting_reason_order = self._awaiting_reason_order
            self._awaiting_reason_order = None
            receipts = []
            try:
                message = message.strip()
                if CANCEL_QUESTION.fullmatch(message):
                    content = self._answer_cancel_question(receipts)
                elif awaiting_reason_order and LOGISTICS_REASON.fullmatch(message.rstrip("。！!")):
                    content = self._draft_response(awaiting_reason_order, message.rstrip("。！!"), receipts)
                    if self._session.pending is None:
                        content = None
                else:
                    content = None
                if content:
                    self._history.extend([{"role": "user", "content": message}, {"role": "assistant", "content": content}])
                    return self._result("ok", content, receipts)
                return self._run_model_turn(message, receipts)
            except (OSError, ValueError, TypeError, KeyError, IndexError, sqlite3.Error):
                self._session.pending = None
                self._session.selected_order = previous_order
                self._awaiting_reason_order = awaiting_reason_order
                return self._result("retry", "本轮未完成，请重试。", receipts)

    def _server_tool(self, name, args, receipts):
        try:
            result = self._session.call(name, args)
        except ValueError as error:
            result = {"error": str(error)}
        receipts.append({"tool": name, "result": result, "origin": "server"})
        return result

    def _owned_orders_for_turn(self, receipts):
        for receipt in reversed(receipts):
            if receipt["tool"] == "list_orders" and isinstance(receipt["result"], list):
                return receipt["result"]
        return self._server_tool("list_orders", {}, receipts)

    def _answer_cancel_question(self, receipts):
        orders = self._server_tool("list_orders", {}, receipts)
        selected = next((order for order in orders if order["id"] == self._session.selected_order), None)
        if not selected and len(orders) != 1:
            return ("请先选择要查询的订单。系统无法直接取消订单。" if orders
                    else "当前客户暂无可查询的订单。系统无法直接取消订单。")
        order_id = (selected or orders[0])["id"]
        item = self._server_tool("lookup", {"order_id": order_id}, receipts)
        if "error" in item:
            return item["error"]
        shipping = item["shipping"] or "暂无物流更新"
        return f"订单 {order_id} 的物流状态为{shipping}。本系统无法直接取消订单，请通过有权限的渠道核实。"

    def _resolve_draft_order(self, target, receipts):
        if not target:
            return None
        orders = self._owned_orders_for_turn(receipts)
        if re.fullmatch(CURRENT_ORDER, target):
            matches = [order for order in orders if order["id"] == self._session.selected_order]
        else:
            product = re.sub(r"^(?:这件|这款|这个|那件|那款)", "", target)
            product = re.sub(r"\s+", "", product).casefold()
            matches = [order for order in orders if target.casefold() == order["id"].casefold()
                       or (product and product in re.sub(r"\s+", "", order["title"] or "").casefold())]
        return matches[0]["id"] if len(matches) == 1 else None

    def _draft_response(self, order_id, reason, receipts):
        draft = self._server_tool("draft_ticket", {"order_id": order_id, "reason": reason}, receipts)
        if "error" in draft:
            return draft["error"]
        return f"已为订单 {order_id} 按您描述的原因「{self._session.pending.reason}」起草售后申请。请使用独立的确认操作提交。"

    def _finish_explicit_draft(self, message, receipts):
        if self._session.pending:
            return None
        request = explicit_draft_request(message)
        if request:
            target, reason = request
            order_id = self._resolve_draft_order(target, receipts)
            if order_id:
                return self._draft_response(order_id, reason, receipts)
        request_without_reason = DRAFT_REQUEST.fullmatch(message.rstrip("。！!"))
        if request_without_reason:
            self._awaiting_reason_order = self._resolve_draft_order(request_without_reason["target"], receipts)
        return None

    def _run_model_turn(self, message, receipts):
        turn = [{"role": "user", "content": message}]
        seen = set()
        for _ in range(MAX_MODEL_ROUNDS):
            prompt = SYSTEM_PROMPT
            if self._session.selected_order:
                order_id = self._session.selected_order
                prompt += f" 当前会话已选订单为 {order_id}。"
            messages = [{"role": "system", "content": prompt}, *self._history, *turn]
            answer = self._complete(messages, schemas())
            if not isinstance(answer, dict):
                raise ValueError("模型没有返回可用的消息")
            content = answer.get("content")
            if content is not None and not isinstance(content, str):
                raise ValueError("模型回复格式无效")
            raw_calls = answer.get("tool_calls")
            calls = parse_tool_calls(raw_calls) if raw_calls is not None else []
            if not calls:
                if not content or not content.strip():
                    raise ValueError("模型回复为空")
                content = self._finish_explicit_draft(message, receipts) or content
                turn.append({"role": "assistant", "content": content})
                self._history.extend(turn)
                return self._result("ok", content, receipts)
            if len(seen) + len(calls) > MAX_TOOL_CALLS:
                raise ValueError("本轮工具调用达到上限")
            turn.append({"role": "assistant", "content": content, "tool_calls": calls})
            for call in calls:
                if call["id"] in seen:
                    raise ValueError("本轮工具调用标识重复")
                seen.add(call["id"])
                receipt = self._call_tool(call)
                receipts.append(receipt)
                turn.append({
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": json.dumps(receipt["result"], ensure_ascii=False),
                })
        raise ValueError("本轮模型回复达到上限")


def chat(session):
    configured_model = None

    def complete(messages, tools):
        return configured_model(messages, tools)

    conversation = Conversation(session, complete)
    print("输入 /退出 结束，/选单 订单号 选择订单，/取消 清除草稿。")
    print("物流演示可用 /查物流、/报告未收到、/确认取回，命令后填订单号。")
    print("商品演示可用 /商品目录、/对比商品 商品编号 商品编号。")
    while True:
        try:
            msg = input("客户 > ").strip()
        except EOFError:
            return
        if msg == "/退出":
            return
        if not msg:
            continue
        command, _, argument = msg.partition(" ")
        try:
            if command == "/取消":
                draft = conversation.draft
                if draft is None:
                    print("暂无待确认草稿")
                else:
                    conversation.cancel(draft["id"])
                    print("已清除草稿")
                continue
            if command == "/确认":
                receipt = conversation.confirm(argument.strip())
                print("工单回执", json.dumps(receipt, ensure_ascii=False))
                continue
            if command == "/撤销" and argument.isdecimal():
                print("工单回执", json.dumps(conversation.withdraw(int(argument)), ensure_ascii=False))
                continue
            if command == "/查物流":
                receipt = conversation.check_shipment(argument.strip())
                print("物流回执", json.dumps(receipt, ensure_ascii=False))
                continue
            if command == "/商品目录":
                print("商品回执", json.dumps(session.call("list_products", {}), ensure_ascii=False))
                continue
            if command == "/对比商品":
                items = argument.split()
                if len(items) != 2:
                    raise ValueError("请提供两个商品编号")
                receipt = session.call("compare_products", {"first": items[0], "second": items[1]})
                print("商品回执", json.dumps(receipt, ensure_ascii=False))
                continue
            if command in ("/报告未收到", "/确认取回"):
                receipt = conversation.update_delivery_dispute(argument.strip(), confirm=command == "/确认取回")
                print("物流回执", json.dumps(receipt, ensure_ascii=False))
                continue
            if command == "/选单":
                result = conversation.select_order(argument.strip())
            else:
                if configured_model is None:
                    configured_model = model_completion_from_env(retry_transient=True)
                result = conversation.run_turn(msg)
        except ValueError as error:
            print(error)
            continue
        for receipt in result["receipts"]:
            print("工具回执", receipt["tool"], json.dumps(receipt["result"], ensure_ascii=False))
        print("客服 >", result["message"])
        draft = result["draft"]
        if draft:
            print(f"待提交订单 {draft['order_id']}，原因为「{draft['reason']}」。")
            if draft["quantity"] is not None:
                amount = partial.money(draft["amount_cents"]) + " 元" if draft["amount_cents"] is not None else "待人工核实"
                print(f"商品行 {draft['line_id'] or '待核对'}，退 {draft['quantity']} 件，预计金额 {amount}。")
            print(f"同意请单独输入 /确认 {draft['id']}")


def selftest():
    db = sqlite3.connect(":memory:")
    setup(db)
    demo(db)
    session = Session(db,"demo")
    assert len(session.call("list_orders",{})) == 2
    assert session.call("lookup",{"order_id":"T101"})["shipping"] is None
    try:
        session.call("lookup",{"order_id":"T201"})
    except ValueError:
        pass
    else:
        raise AssertionError("客户归属失败")
    for _ in range(2):
        session.call("draft_ticket",{"order_id":"T101","reason":"希望申请售后"})
        receipt = session.confirm(session.pending.id)
    assert db.execute("SELECT count(*) FROM tickets").fetchone()[0] == 1
    tid = receipt["id"]
    try:
        finance(db,"refund",tid)
    except ValueError:
        pass
    else:
        raise AssertionError("审批检查失败")
    finance(db,"approve",tid)
    finance(db,"refund",tid)
    finance(db,"refund",tid)
    assert db.execute("SELECT count(*) FROM ledger").fetchone()[0] == 1
    print("通过：多单、缺失物流、客户归属、重复建单、审批和重复退款")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--db",default="aftercare.sqlite")
    sub = p.add_subparsers(dest="command",required=True)
    sub.add_parser("selftest")
    sub.add_parser("demo")
    sub.add_parser("partial-demo")
    sub.add_parser("catalog-demo")
    sub.add_parser("merchant-brief").add_argument("shop", choices=catalog.SHOPS)
    sub.add_parser("migrate-copy").add_argument("source")
    sub.add_parser("cases")
    sub.add_parser("import").add_argument("folder",type=Path)
    sub.add_parser("chat").add_argument("customer")
    shipping = sub.add_parser("logistics").add_subparsers(dest="logistics_action", required=True)
    shipping.add_parser("seed")
    shipping.add_parser("advance").add_argument("at")
    event = shipping.add_parser("event")
    event.add_argument("order_id")
    event.add_argument("event_id")
    event.add_argument("kind", choices=logistics.EVENT_LABELS)
    event.add_argument("at")
    event.add_argument("--note", default="")
    f = sub.add_parser("finance")
    f.add_argument("action",choices=["report","approve","refund","reject"])
    f.add_argument("ticket",nargs="?",type=int)
    a = p.parse_args()
    if a.command == "selftest":
        return selftest()
    if a.command == "migrate-copy":
        return migrate_copy(a.source, a.db)
    if a.command == "merchant-brief":
        print(json.dumps(read_merchant_summary(a.db, a.shop), ensure_ascii=False, indent=2))
        return
    with sqlite3.connect(a.db) as db:
        setup(db)
        if a.command == "import":
            import_data(db,a.folder)
        elif a.command == "demo":
            demo(db)
            print("示例客户 demo，可运行 chat demo")
        elif a.command == "partial-demo":
            demo(db)
            partial.seed(db)
            print("已初始化部分退货演示订单 T301、T302")
        elif a.command == "catalog-demo":
            catalog.seed(db)
            print("已初始化 P3 虚构商品和演示店铺")
        elif a.command == "cases":
            for row in db.execute("SELECT id,customer,order_id,first_query FROM cases ORDER BY id"):
                print(*row,sep="\t")
        elif a.command == "chat":
            chat(Session(db,a.customer))
        elif a.command == "logistics":
            if a.logistics_action == "seed":
                receipt = logistics.seed(db)
            elif a.logistics_action == "advance":
                receipt = logistics.advance(db, a.at)
            else:
                receipt = logistics.replay(db, a.order_id, a.event_id, a.kind, a.at, a.note)
            print(json.dumps(receipt, ensure_ascii=False, indent=2))
        else:
            print(json.dumps(finance(db,a.action,a.ticket),ensure_ascii=False,indent=2))


if __name__ == "__main__":
    try:
        main()
    except (ValueError,OSError,sqlite3.Error) as error:
        raise SystemExit(str(error))
