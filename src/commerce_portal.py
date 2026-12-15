"""Loopback-only commerce assistant for guest, demo buyer and support sessions."""

import argparse
import json
import re
import secrets
import sqlite3
import logging
from contextlib import closing, nullcontext
from dataclasses import asdict
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Event, Lock, Thread
from time import monotonic
from urllib.parse import parse_qs, quote, urlsplit

from aftercare import Session
from aftercare_web import Handler, require_text
from commerce_agent import OFFER_INTENTS, ORDER_DATA, PRODUCT_NUMBER, BuyerAgent, calendar, has_table, query_intents, tracking
from commerce_coupons import seed_coupon_campaigns
from commerce_data import password_digest
from commerce_guest import (BUYER_ID, BUYER_INTRO, BUYER_PROMPT, PROFILE_QUERY, SCOPE_REPLY, SHOPPING_SUBJECT,
                            browse_catalogue, buyer_id_required, conversation_boundary, public_answer, subject_from)
from commerce_model import live_completion
from commerce_recommend import seed_phone_specs, shopping_context
from project_paths import ROOT
import return_service as returns
import shopping_goals as goals


WEB = ROOT / "web"
ASSETS = {
    "/": ("commerce.html", "text/html; charset=utf-8"),
    "/commerce.css": ("commerce.css", "text/css; charset=utf-8"),
    "/commerce.js": ("commerce.js", "text/javascript; charset=utf-8"),
}


def messages(db, customer):
    return [dict(row) for row in db.execute("""
        SELECT order_id,role,message,created_at FROM (
            SELECT id,order_id,role,message,created_at FROM portal_messages
            WHERE customer=? ORDER BY id DESC LIMIT 200
        ) ORDER BY id
    """, (customer,))]


def remember(db, customer, order_id, *entries):
    with db:
        db.executemany("INSERT INTO portal_messages(customer,order_id,role,message) VALUES (?,?,?,?)",
                       ((customer, order_id, role, text) for role, text in entries))


def portal_state(db, role, username=None):
    return {"role": role, "id": username, "calendar": calendar(db),
            "specs": has_table(db, "portal_product_specs"), "shipping": has_table(db, "portal_shipping_policies")}


class Login:
    def __init__(self, account, complete=None):
        self.username = account["username"]
        self.role = account["role"]
        self.customer = account["customer"]
        self.business = Session(None, self.customer) if self.customer else None
        self.agent = BuyerAgent(self.business, self.customer, complete) if self.business else None
        self.shopping = None
        self.catalogue_topic = False
        self.suggested_skus = ()
        self.reply_style = None
        self.large_text = False
        self.lock = Lock()
        self.expires = monotonic() + 8 * 3600

    def view(self, db):
        state = portal_state(db, self.role, self.username)
        if self.business:
            state.update(messages=messages(db, self.customer), selected=self.business.selected_order,
                         draft=asdict(self.business.pending) if self.business.pending else None,
                         choices=self.agent.choices(), live=self.agent.complete is not None, receipts=self.agent.receipts,
                         suggested_skus=self.suggested_skus)
            if goals.eligible(db, self.customer):
                state.update(goal_available=True, goal=goals.view(db, self.customer))
            state.update(return_intent=returns.pending(db, self.customer))
            state.update(large_text=self.large_text)
        elif self.role == "staff":
            state["goal_available"] = has_table(db, "goal_tasks")
        return state


class CommerceServer(ThreadingHTTPServer):
    def __init__(self, port, database, complete=None, *, goal_traces=None):
        self.goal_traces = goal_traces or {}
        self.complete = complete
        self.database = database.resolve()
        self.sessions = {}
        self.guest_notices = {}
        self.lock = Lock()
        super().__init__(("127.0.0.1", port), CommerceHandler)
        self.stop_goals = Event()
        self.goal_worker = None
        with self.connect() as db:
            returns.install(db)
            if has_table(db, "shopping_goals"):
                goals.install(db)
                self.goal_worker = Thread(target=self.run_goals, name="shopping-goals", daemon=True)
                self.goal_worker.start()

    def run_goals(self):
        while not self.stop_goals.wait(0.5):
            try:
                with self.connect() as db:
                    jobs = goals.scheduled(db)
                    for gid, trace in self.goal_traces.items():
                        trace.write("timeline", event="scan", due=any(j["id"] == gid for j in jobs))
                    for job in jobs:
                        if self.stop_goals.is_set():
                            return
                        current = goals.owned(db, job["customer"], job["id"])
                        trace = self.goal_traces.get(job["id"])
                        with trace.turn() if trace else nullcontext():
                            if trace:
                                trace.write("timeline", event="wake", trigger=job["trigger"])
                            result = goals.plan(db, current, job["trigger"], self.complete)
                            if trace:
                                trace.write("timeline", event="job_end")
                                trace.finished.set()
                        if result:
                            logging.info("shopping goal %s wake=%s", job["id"], job["trigger"])
            except (ValueError, sqlite3.Error):
                logging.exception("Shopping goal scheduler failed")

    def server_close(self):
        self.stop_goals.set()
        super().server_close()

    def connect(self):
        db = sqlite3.connect(self.database.as_uri() + "?mode=rw", uri=True, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return closing(db)

    def session(self, token):
        with self.lock:
            account = self.sessions.get(token)
            if account and account.expires <= monotonic():
                self.sessions.pop(token)
                return None
            return account


class CommerceHandler(Handler):
    cookie_name = "commerce_portal_session"

    def guest_view(self, db, message=None, reply=None, *, awaiting_buyer=None, offers=None,
                   buyer_hint=None, next_question=None, notice_token=None):
        state = portal_state(db, "guest")
        state["live"] = self.server.complete is not None
        state["goal_available"] = has_table(db, "goal_buyers")
        state["messages"] = ([{"role": "buyer", "message": message}, {"role": "agent", "message": reply}]
                             if message is not None else [])
        if awaiting_buyer is not None:
            state["awaiting_buyer"] = awaiting_buyer
        if buyer_hint:
            state.update(buyer_hint=buyer_hint, next_question=next_question)
        if notice_token:
            state["notice_token"] = notice_token
        if offers is not None:
            state.update(pending_offer=offers.pending_offer, offer_product=offers.product_id)
            if offers.catalogue_topic is not None:
                state["catalogue_topic"] = offers.catalogue_topic
            if offers.recommendation:
                state.update(shopping_context=asdict(offers.recommendation.request), suggested_skus=offers.recommendation.skus)
        return self._json(200, {"state": state})

    def do_GET(self):
        if not self._valid_host():
            return self._json(403, {"error": "请使用本机地址打开网页。"})
        path = urlsplit(self.path)
        if path.path in ASSETS:
            filename, mime = ASSETS[path.path]
            return self._reply(200, (WEB / filename).read_bytes(), mime)
        account = self.server.session(self._token())
        if path.path == "/api/catalogue" or (path.path == "/api/state" and account is None):
            try:
                with self.server.connect() as db:
                    if path.path == "/api/catalogue":
                        return self._json(200, {"products": browse_catalogue(db)})
                    return self.guest_view(db)
            except sqlite3.Error:
                return self._json(503, {"error": "演示数据库暂时不可用，请重试。"})
        if account is None:
            return self._json(401, {"error": "请先登录企业售后工作台。" if path.path.startswith("/api/staff/") else BUYER_PROMPT})
        if path.path.startswith("/api/staff/") and account.role != "staff":
            return self._json(403, {"error": "仅企业售后账号可访问。"})
        try:
            with account.lock, self.server.connect() as db:
                if path.path == "/api/state":
                    return self._json(200, {"state": account.view(db)})
                if path.path == "/api/returns" and account.role == "buyer":
                    order = parse_qs(path.query).get("order", [None])[0]
                    if order:
                        return self._json(200, {"lines": returns.lines(db, account.customer, order)})
                    return self._json(200, {"orders": returns.order_list(db, account.customer),
                                            "cases": returns.list_cases(db, account.customer)})
                if path.path == "/api/staff/returns":
                    return self._json(200, {"cases": returns.list_cases(db), "metrics": returns.metrics(db)})
                if ((path.path == "/api/returns/evidence" and account.role == "buyer")
                        or (path.path == "/api/staff/returns/evidence" and account.role == "staff")):
                    file_id = int(parse_qs(path.query).get("file", ["0"])[0])
                    file = returns.evidence(db, account.customer, file_id)
                    name = quote(file["name"], safe="")
                    return self._reply(200, file["body"], "application/octet-stream",
                                       attachment=f"attachment; filename*=UTF-8''{name}")
                if path.path == "/api/staff/customers":
                    rows = db.execute("""
                        SELECT p.customer,p.display_name,count(o.id) AS order_count
                        FROM portal_profiles p LEFT JOIN orders o ON o.customer=p.customer
                        GROUP BY p.customer ORDER BY p.customer
                    """)
                    return self._json(200, {"customers": [dict(row) for row in rows]})
                if path.path == "/api/staff/goal-tasks":
                    return self._json(200, {"tasks": goals.staff_queue(db)})
                if path.path == "/api/staff/policies":
                    rows = db.execute("""
                        SELECT product_id,title,category,days,return_terms,exchange_terms
                        FROM portal_policies ORDER BY category,product_id
                    """)
                    return self._json(200, {"policies": [dict(row) for row in rows]})
                if path.path == "/api/staff/products":
                    if not has_table(db, "portal_product_specs"):
                        return self._json(404, {"error": "当前演示库没有商品参数。"})
                    rows = db.execute("""
                        SELECT p.product_id,p.title,p.category,s.kind,s.attributes
                        FROM portal_policies p JOIN portal_product_specs s USING(product_id)
                        ORDER BY p.category,p.title,p.product_id
                    """)
                    products = [{**dict(row), "attributes": json.loads(row["attributes"])} for row in rows]
                    return self._json(200, {"products": products})
                if path.path == "/api/staff/shipping":
                    if not has_table(db, "portal_shipping_policies"):
                        return self._json(404, {"error": "当前演示库没有省级配送政策。"})
                    origin = db.execute("SELECT origin FROM portal_shipping_config WHERE id=1").fetchone()[0]
                    rules = db.execute("SELECT * FROM portal_shipping_policies ORDER BY fee_cents,min_days,province")
                    return self._json(200, {"origin": origin, "rules": [dict(row) for row in rules]})
                if path.path == "/api/staff/recent":
                    snapshot = calendar(db)
                    if not snapshot:
                        return self._json(404, {"error": "当前演示库没有七天订单。"})
                    orders = db.execute("""
                        SELECT o.customer,o.id,o.title,o.carrier,d.waybill,d.ordered_at,
                               d.product_id,p.category,r.arrival
                        FROM portal_recent_orders r JOIN orders o ON o.id=r.order_id
                        JOIN portal_orders d ON d.order_id=o.id JOIN portal_policies p ON p.product_id=d.product_id
                        ORDER BY d.ordered_at DESC,o.id
                    """)
                    return self._json(200, {"orders": [dict(row) for row in orders],
                                            "nodes": tracking(db), "calendar": snapshot})
                if path.path == "/api/staff/promotions":
                    snapshot = calendar(db)
                    if not snapshot:
                        return self._json(404, {"error": "当前演示库没有分时优惠价。"})
                    sql = """SELECT r.product_id,p.title,p.category,r.from_date,r.through_date,
                                    r.reference_cents,r.price_cents
                             FROM portal_promotions r JOIN portal_policies p USING(product_id)"""
                    args = ()
                    if parse_qs(path.query).get("period") != ["all"]:
                        sql += " WHERE r.from_date<=? AND r.through_date>=?"
                        args = (snapshot["as_of"], snapshot["from_date"])
                    rows = db.execute(sql + " ORDER BY p.category,r.product_id,r.from_date DESC", args)
                    return self._json(200, {"offers": [dict(row) for row in rows]})
                if path.path == "/api/staff/detail":
                    customer = parse_qs(path.query).get("customer", [""])[0]
                    profile = db.execute("SELECT * FROM portal_profiles WHERE customer=?", (customer,)).fetchone()
                    if not profile:
                        return self._json(404, {"error": "没有该演示买家。"})
                    profile = dict(profile)
                    if has_table(db, "portal_shipping_policies"):
                        region = db.execute("SELECT province FROM portal_delivery_provinces WHERE customer=?",
                                            (customer,)).fetchone()
                        if region:
                            profile["province"] = region["province"]
                    orders = db.execute(ORDER_DATA + " WHERE o.customer=? ORDER BY d.ordered_at DESC", (customer,))
                    tickets = db.execute("""
                        SELECT t.id,t.order_id,t.reason,t.status FROM tickets t JOIN orders o ON o.id=t.order_id
                        WHERE o.customer=? ORDER BY t.id DESC
                    """, (customer,))
                    return self._json(200, {"profile": profile, "orders": [dict(row) for row in orders],
                                            "messages": messages(db, customer), "tickets": [dict(row) for row in tickets]})
        except ValueError as error:
            return self._json(400, {"error": str(error)})
        except sqlite3.Error:
            return self._json(503, {"error": "演示数据库暂时不可用，请重试。"})
        return self._json(404, {"error": "未找到这个页面。"})

    def start_session(self, db, account, *, resumed=False):
        token = secrets.token_urlsafe(32)
        with self.server.lock:
            self.server.sessions.pop(self._token(), None)
            self.server.sessions[token] = account
        return self._json(200, {"state": account.view(db), "resumed": resumed}, token)

    def login(self, db, payload):
        role = payload.get("role")
        if role not in ("buyer", "staff"):
            return self._json(400, {"error": "请选择登录入口。"})
        username = require_text(payload, "id", 40)
        if role == "buyer":
            username = username.upper()
        password = require_text(payload, "password", 100)
        row = db.execute("SELECT * FROM portal_accounts WHERE username=? AND role=?", (username, role)).fetchone()
        salt = row["salt"] if row else b"\0" * 16
        expected = row["password_hash"] if row else b"\0" * 32
        valid = secrets.compare_digest(password_digest(password, salt), expected)
        if not valid or not row:
            return self._json(401, {"error": "账号、密码或登录身份有误。"})
        account = Login(row, self.server.complete if role == "buyer" else None)
        pending = payload.get("pending_query")
        resumed = False
        if role == "buyer" and isinstance(pending, str) and pending.strip():
            question = require_text(payload, "pending_query", 600)
            token = payload.get("notice_token")
            entry = None
            if isinstance(token, str):
                with self.server.lock:
                    entry = self.server.guest_notices.pop(token, None)
            account.business.db = db
            try:
                time = entry[2] if entry and entry[0] > monotonic() and entry[1] == question else None
                self.buyer_reply(db, account, question, notice_time=time)
            finally:
                account.business.db = None
            resumed = True
        return self.start_session(db, account, resumed=resumed)

    def guest_ask(self, db, payload):
        message = require_text(payload, "message", 600)
        if boundary := conversation_boundary(message):
            return self.guest_view(db, message, boundary)
        intro = BUYER_INTRO.fullmatch(message)
        question = intro["question"].strip(" \t\r\n，,：:。！？?!；;") if intro else message
        if returns.declared(question):
            token = secrets.token_urlsafe(18)
            now = monotonic()
            with self.server.lock:
                self.server.guest_notices = {key: value for key, value in self.server.guest_notices.items()
                                             if value[0] > now}
                self.server.guest_notices[token] = (now + 8 * 3600, question, returns.clock(db))
            return self.guest_view(db, message, "请先登录，登录后可以继续办理这条退换货申请。",
                                   awaiting_buyer=True, buyer_hint=intro["id"].upper() if intro else None,
                                   next_question=question, notice_token=token)
        if not intro or BUYER_ID.search(intro["question"]):
            if returns.POLICY_QUERY.search(message) and not buyer_id_required(message, query_intents(message)):
                return self.guest_view(db, message, returns.POLICY_TEXT, awaiting_buyer=False)
            if has_table(db, "goal_buyers") and goals.START_GOAL.search(message):
                return self.guest_view(db, message, "要保存这次需求并接着跟进，请先登录买家账号。",
                                       awaiting_buyer=True)
            if buyer_id_required(message, query_intents(message)) or returns.ORDER.search(message):
                return self.guest_view(db, message, "请先登录买家账号，登录后我会接着处理这条。", awaiting_buyer=True)
            pending = payload.get("pending_offer")
            pending = OFFER_INTENTS.intersection(item for item in pending if isinstance(item, str)) if isinstance(pending, list) else ()
            product_id = payload.get("offer_product")
            if not isinstance(product_id, str) or not PRODUCT_NUMBER.fullmatch(product_id):
                product_id = None
            offers = public_answer(db, message, pending, product_id, shopping_context(payload.get("shopping_context")),
                                   catalogue_topic=payload.get("catalogue_topic") is True)
            return self.guest_view(db, message, offers.text if offers else SCOPE_REPLY,
                                   awaiting_buyer=False, offers=offers)
        return self.guest_view(db, message, "请先登录买家账号，再办理本人订单。",
                               awaiting_buyer=True, buyer_hint=intro["id"].upper(), next_question=question)

    def do_POST(self):
        origin = self.headers.get("Origin")
        if not self._valid_host() or (origin and origin != f"http://{self.headers['Host']}"):
            return self._json(403, {"error": "请从本机演示页发起操作。"})
        path = urlsplit(self.path).path
        try:
            if path == "/api/returns/evidence":
                return self.upload_return_evidence()
            payload = self._read_json()
            with self.server.connect() as db:
                if path == "/api/login":
                    return self.login(db, payload)
                account = self.server.session(self._token())
                if path == "/api/logout":
                    with self.server.lock:
                        self.server.sessions.pop(self._token(), None)
                    return self.guest_view(db)
                if not account:
                    if path == "/api/ask":
                        return self.guest_ask(db, payload)
                    return self._json(401, {"error": BUYER_PROMPT})
                if account.role == "staff" and path == "/api/staff/returns":
                    with account.lock:
                        if self.server.session(self._token()) is not account:
                            return self._json(401, {"error": "会话已结束，请重新登录。"})
                        case = require_case_id(payload)
                        receipt = returns.transition(db, case, require_text(payload, "event_key", 100),
                                                     "merchant", "approve", optional_text(payload, "reason", 400))
                    return self._json(200, {"case": receipt})
                if account.role == "staff" and path == "/api/staff/goal-task":
                    if not has_table(db, "goal_tasks"):
                        return self._json(404, {"error": "当前演示库未启用签收核查。"})
                    task_id = payload.get("id")
                    action = require_text(payload, "action", 20)
                    if type(task_id) is not int or task_id < 1:
                        raise ValueError("核查编号无效。")
                    result = require_text(payload, "result", 400) if action == "resolve" else None
                    with account.lock:
                        if self.server.session(self._token()) is not account:
                            return self._json(401, {"error": "会话已结束，请重新登录。"})
                        goals.staff_update(db, account.username, task_id, action, result)
                    return self._json(200, {"tasks": goals.staff_queue(db)})
                if account.role != "buyer":
                    return self._json(403, {"error": "售后工作台为只读，请从买家面板提交申请。"})
                with account.lock:
                    if self.server.session(self._token()) is not account:
                        return self._json(401, {"error": "会话已结束，请重新登录买家账号。"})
                    account.business.db = db
                    try:
                        return self.buyer_action(path, db, account, payload)
                    finally:
                        account.business.db = None
        except (ValueError, UnicodeError) as exc:
            return self._json(400, {"error": str(exc)})
        except sqlite3.Error:
            return self._json(503, {"error": "演示数据库暂时不可用，请重试。"})

    def upload_return_evidence(self):
        account = self.server.session(self._token())
        if account is None or account.role != "buyer":
            return self._json(401, {"error": BUYER_PROMPT})
        length = int(self.headers.get("Content-Length", 0))
        content_type = self.headers.get_content_type()
        if not 0 < length <= returns.EVIDENCE_LIMIT or content_type not in returns.EVIDENCE_TYPES:
            raise ValueError("请上传 8 MB 以内的照片、视频或 PDF。")
        query = parse_qs(urlsplit(self.path).query)
        case = int(query.get("case", ["0"])[0])
        with account.lock, self.server.connect() as db:
            if self.server.session(self._token()) is not account:
                return self._json(401, {"error": "会话已结束，请重新登录买家账号。"})
            returns.case_row(db, case, account.customer)
            body = self.rfile.read(length)
            if len(body) != length:
                raise ValueError("凭证上传不完整，请重试。")
            file_id = returns.add_evidence(db, account.customer, case, query.get("name", [""])[0], content_type, body)
        return self._json(200, {"file_id": file_id})

    def buyer_reply(self, db, account, message, *, notice_time=None):
        account.agent.receipts = []
        if boundary := conversation_boundary(message):
            remember(db, account.customer, None, ("buyer", message), ("agent", boundary))
            return
        account.business.pending = None
        account.suggested_skus = ()
        order_id = None
        intents = query_intents(message)
        if "大字" in message:
            account.large_text = True
        if "简短" in message:
            account.reply_style = "brief"
        elif "一步一步" in message or "逐步" in message:
            account.reply_style = "steps"
        if returns.declared(message):
            try:
                reply = returns.notice(db, account.customer, message, notice_time, account.reply_style == "brief")
                account.agent.receipts = [{"tool": "return_notice"}]
            except ValueError as exc:
                reply = str(exc)
            remember(db, account.customer, None, ("buyer", message), ("agent", reply))
            return
        if not returns.ORDER.search(message) and returns.POLICY_QUERY.search(message):
            reply = returns.POLICY_TEXT
            if account.reply_style == "brief":
                reply = "完好商品先核无理由条件，质量问题可文字描述。请按实际收到时间申请。"
            elif account.reply_style == "steps":
                reply = "第一步，登录买家账号。第二步，在退换货办理中选订单和商品。第三步，确认申请后按显示的状态办理寄回。\n" + reply
            remember(db, account.customer, None, ("buyer", message), ("agent", reply))
            return
        order = returns.ORDER.search(message)
        selected = order[0].upper() if order else account.business.selected_order
        if "progress" in intents:
            cases = [entry for entry in returns.list_cases(db, account.customer)
                     if not selected or entry["order_id"] == selected]
            if cases:
                reply = "\n".join(f"申请 #{entry['id']} {entry['title']} · {entry['label']}。{entry['reason']}"
                                  for entry in cases[:5])
                account.agent.receipts = [{"tool": "return_progress", "order_id": cases[0]["order_id"]}]
                remember(db, account.customer, cases[0]["order_id"], ("buyer", message), ("agent", reply))
                return
        if selected and "投诉" in message:
            returns.record_complaint(db, account.customer, selected)
        alternative = returns.alternative_reply(db, account.customer, selected, message)
        if alternative:
            remember(db, account.customer, order[0].upper() if order else account.business.selected_order,
                     ("buyer", message), ("agent", alternative))
            return
        if not intents and re.fullmatch(r"(?:请|能否)?(?:用|改成|切换到)?(?:大字(?:显示)?|简短(?:点|回答|一点)?|一步一步(?:讲|说)?|逐步(?:讲解|说明)?)[。！!]?", message):
            remember(db, account.customer, None, ("buyer", message), ("agent", "好的，我会按您的偏好显示。"))
            return
        private = buyer_id_required(message, intents) or bool(order)
        # A signed-in buyer can ask for combined product and delivery details of a matching purchase.
        if not private and {"specs", "shipping"} <= intents and "公开" not in message:
            private = bool(account.agent.named_orders(message))
        public = None if private else public_answer(
            db, message, account.agent.offer_intents, account.agent.offer_product, account.shopping,
            catalogue_topic=account.catalogue_topic, customer=account.customer,
        )
        if public and public.needs_product and selected and "公开" not in message:
            private, public = True, None
        new_product_topic = public and (public.catalogue_topic or subject_from(SHOPPING_SUBJECT, message))
        goal_reply = None
        if not BUYER_ID.search(message) and (not new_product_topic or goals.START_GOAL.search(message)):
            goal_reply = goals.buyer_message(db, account.customer, message, self.server.complete)
        if goal_reply:
            reply = goal_reply
            account.shopping = None
            account.catalogue_topic = False
        elif BUYER_ID.search(message):
            reply = "当前已关联买家 ID。要使用另一个 ID，请先点击「切换买家」。"
        elif PROFILE_QUERY.search(message):
            profile = db.execute("SELECT * FROM portal_profiles WHERE customer=?", (account.customer,)).fetchone()
            reply = (f"当前演示买家资料\n姓名：{profile['display_name']}\n年龄：{profile['age']} 岁\n"
                     f"收货地址：{profile['address']}\n注册日期：{profile['registered_on']}")
            account.agent.receipts = [{"tool": "buyer_profile"}]
        elif public:
            if public.catalogue_topic is not None:
                account.catalogue_topic = public.catalogue_topic
                if public.catalogue_topic:
                    account.shopping = None
            if public.recommendation:
                account.shopping = public.recommendation.request
                account.suggested_skus = public.recommendation.skus
                account.agent.receipts = [{"tool": "recommend_products"}] if account.suggested_skus else []
            account.agent.offer_intents = set(public.pending_offer)
            account.agent.offer_product = public.product_id
            reply = public.text
        elif private or account.agent.application:
            try:
                order_id, reply = account.agent.answer(message)
                if account.business.pending:
                    account.business.pending = None
                    reply = returns.notice(db, account.customer, f"申请退货 {order_id}" if order_id else "申请退货")
                    account.agent.receipts = [{"tool": "return_notice"}]
            except ValueError as exc:
                reply = str(exc)
        else:
            reply = SCOPE_REPLY
        remember(db, account.customer, order_id, ("buyer", message), ("agent", reply))

    def buyer_action(self, path, db, account, payload):
        business = account.business
        if path == "/api/ask":
            self.buyer_reply(db, account, require_text(payload, "message", 600))
        elif path == "/api/returns":
            return self.buyer_return(db, account, payload)
        elif path == "/api/goal":
            if not goals.eligible(db, account.customer):
                raise ValueError("当前买家未启用购物目标演示。")
            goal_id = require_text(payload, "goal_id", 80)
            operation = require_text(payload, "action", 40)
            if operation == "confirm":
                reply = goals.confirm(db, account.customer, goal_id, require_text(payload, "token", 100), self.server.complete)
            elif operation in ("pause", "resume", "cancel"):
                reply = goals.control(db, account.customer, goal_id, operation, self.server.complete)
            elif operation == "recheck":
                current = goals.require_goal(db, account.customer, goal_id)
                reply = goals.plan(db, current, "buyer", self.server.complete)
            elif operation == "confirm_receipt":
                reply = goals.close_dispute(db, account.customer, goal_id)
            elif operation == "prepare_order_cancel":
                reply = goals.prepare_order_cancellation(db, account.customer, goal_id)
            elif operation in ("confirm_order_cancel", "dismiss_order_cancel"):
                reply = goals.decide_order_cancellation(
                    db, account.customer, goal_id, require_text(payload, "token", 100),
                    confirm=operation == "confirm_order_cancel",
                )
            else:
                raise ValueError("未知的购物目标操作。")
            remember(db, account.customer, goals.require_goal(db, account.customer, goal_id)["order_id"], ("agent", reply))
        elif path == "/api/confirm":
            draft_id = require_text(payload, "draft_id")
            first = business.pending is not None and business.pending.id == draft_id
            receipt = business.confirm(draft_id)
            account.agent.receipts = [{"tool": "confirm", "order_id": receipt["order_id"], "ticket_id": receipt["id"]}]
            if first:
                remember(db, account.customer, receipt["order_id"], ("buyer", "确认提交售后申请"),
                         ("agent", f"已提交工单 #{receipt['id']}，状态为{receipt['status']}。"))
        elif path == "/api/cancel":
            draft_id = require_text(payload, "draft_id")
            order_id = business.require_draft(draft_id).order_id
            business.cancel(draft_id)
            account.agent.receipts = [{"tool": "cancel", "order_id": order_id}]
            remember(db, account.customer, order_id, ("buyer", "取消售后草稿"), ("agent", "已取消这份草稿。"))
        else:
            return self._json(404, {"error": "没有这个操作。"})
        return self._json(200, {"state": account.view(db)})

    def buyer_return(self, db, account, payload):
        action = require_text(payload, "action", 30)
        if action == "submit":
            quantity, condition = payload.get("quantity"), payload.get("condition_ok")
            kind, basis = payload.get("kind"), payload.get("basis")
            if (type(quantity) is not int or not 1 <= quantity <= 10_000 or type(condition) is not bool
                    or kind not in ("return", "exchange") or basis not in ("no_reason", "quality")):
                raise ValueError("请填写申请类型、数量和商品情况。")
            draft = {"quantity": quantity, "condition_ok": condition, "kind": kind, "basis": basis,
                     "description": optional_text(payload, "description", 600),
                     "evidence": optional_text(payload, "evidence", 500),
                     "special": optional_text(payload, "special", 200),
                     "target_sku": optional_text(payload, "target_sku", 80).upper()}
            result = returns.submit(db, account.customer, require_text(payload, "request_id", 100),
                                    require_text(payload, "order", 80), require_text(payload, "line", 80), draft)
            account.agent.receipts = [{"tool": "return_submitted", "order_id": result["order_id"]}]
            remember(db, account.customer, result["order_id"], ("agent", f"已登记申请 #{result['id']}。{result['reason']}"))
        else:
            case = require_case_id(payload)
            result = returns.transition(db, case, require_text(payload, "event_key", 100), "buyer", action,
                                        optional_text(payload, "value", 600), account.customer)
        return self._json(200, {"case": result, "state": account.view(db)})


def optional_text(payload, key, maximum):
    return require_text(payload, key, maximum) if payload.get(key) else ""


def require_case_id(payload):
    case = payload.get("id")
    if type(case) is not int or case < 1:
        raise ValueError("请提供有效申请编号。")
    return case


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--live", action="store_true", help="use DeepSeek to interpret buyer queries")
    args = parser.parse_args()
    if not args.db.is_file():
        raise SystemExit("请先生成双面板演示数据库。")
    try:
        complete = live_completion() if args.live else None
    except ValueError as error:
        parser.error(str(error))
    with CommerceServer(args.port, args.db, complete) as server:
        with server.connect() as db:
            db.execute("SELECT count(*) FROM portal_accounts").fetchone()
            seed_coupon_campaigns(db)
            seed_phone_specs(db)
        print(f"双面板售后演示 http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
