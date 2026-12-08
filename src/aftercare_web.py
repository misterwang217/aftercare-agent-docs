"""Loopback-only web client for the shared after-sales service."""

import argparse
import json
import re
import secrets
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit

from aftercare import Conversation, Session, demo, model_completion_from_env, read_merchant_summary, setup
import catalog
import partial_returns as partial
import logistics
from project_paths import ROOT


ASSETS = ROOT / "web"
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}
MERCHANT_STATIC = {
    "/": ("merchant.html", "text/html; charset=utf-8"),
    "/style.css": STATIC["/style.css"],
    "/merchant.js": ("merchant.js", "text/javascript; charset=utf-8"),
}
CUSTOMERS = {"demo": "演示客户 A", "other": "演示客户 B"}
COOKIE = "aftercare_session"


def offline_model():
    """The local demo drives the same real business tools as a remote model."""
    timeout_available = True

    def complete(messages, _tools):
        nonlocal timeout_available
        user_index = max(index for index, msg in enumerate(messages) if msg["role"] == "user")
        message = messages[user_index]["content"]
        results = [
            json.loads(entry["content"]) for entry in messages[user_index + 1:] if entry["role"] == "tool"
        ]

        def call(name, **args):
            return {"tool_calls": [{
                "id": f"demo-{len(results) + 1}", "type": "function",
                "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
            }]}

        def reply(text):
            return {"content": text}

        if message == "模拟超时" and timeout_available:
            timeout_available = False
            raise TimeoutError()
        if message == "模拟超时":
            return reply("已恢复，可以继续咨询订单、物流或售后。")
        if any(word in message for word in ("对比", "比较", "哪款", "区别")):
            if not results:
                return call("list_products")
            if len(results) == 1:
                if not results[0]:
                    return reply("当前没有可比较的商品目录。")
                selected = [item["id"] for item in results[0] if item["id"] in message.upper() or item["name"] in message]
                if len(selected) != 2:
                    return reply("请提供两款商品名称，或在商品比较中直接选择。")
                return call("compare_products", first=selected[0], second=selected[1])
            if "error" in results[-1]:
                return reply(results[-1]["error"])
            first, second = results[-1]["products"]
            return reply(f"已对比{first['name']}和{second['name']}，请查看商品比较中的规格和来源。")
        if any(word in message for word in ("售后政策", "能退吗", "可以退吗", "换色")):
            return reply(results[-1]["text"]) if results else call("policy")

        requested = re.search(r"退[^，。！？]{0,12}", message)
        quantity = partial.demo_quantity(requested[0]) if requested else None
        bought = re.search(r"(?:买了|购入)([^，。！？]+)", message)
        bought_quantity = partial.demo_quantity(bought[1]) if bought else None
        if not results and ("上个月" in message or bought_quantity or "青禾" in message):
            filters = {}
            if "上个月" in message:
                filters["period"] = "last_month"
            if bought_quantity:
                filters["quantity"] = bought_quantity
            if "青禾" in message:
                filters["brand"] = "青禾"
            if "背包" in message:
                filters["category"] = "背包"
            return call("search_orders", **filters)
        action = "lookup"
        if any(word in message for word in ("物流进度", "物流跟进", "签收", "包裹进展")):
            action = "shipment_timeline"
        if any(word in message for word in ("工单", "退款进度", "售后进度")):
            action = "progress"
        if any(word in message for word in ("申请售后", "申请退货", "申请退款")):
            action = "draft_ticket"
        if quantity is not None and action != "progress":
            action = "draft_partial_return"
        if results and isinstance(results[-1], dict):
            result = results[-1]
            if "error" in result:
                return reply(result["error"])
            if action == "draft_ticket":
                return reply("已为您准备售后草稿。请核对下方的订单和原因，再使用「确认提交」。")
            if action == "draft_partial_return":
                if result["review_required"]:
                    return reply("已准备人工核查申请。当前资料不足，暂不能确定退款金额。请核对后确认提交。")
                return reply(f"已起草退货 {result['quantity']} 件，预计 {partial.money(result['amount_cents'])} 元。"
                             "请核对商品行、件数和金额，再点击「确认提交」。")
            if action == "progress":
                label = f"工单 #{result['id']}，{result['status']}。" if "id" in result else "暂无售后工单。"
                return reply(label)
            if action == "shipment_timeline":
                fields = [f"订单 {result['order_id']} 当前物流为{result['status']}。"]
                fields.extend(f"{result[key]}。" for key in ("followup", "dispute") if result.get(key))
                if result.get("can_report"):
                    fields.append("如果签收后还未收到，请在订单详情选择「报告未收到」。")
                if result.get("can_confirm"):
                    fields.append("取回包裹后，请在订单详情选择「确认已取回」。")
                return reply("".join(fields))
            fields = [f"已查到「{result['title']}」订单 {result['id']}。"]
            if result["status"]:
                fields.append(f"订单状态为{result['status']}。")
            fields.append(f"物流状态为{result['shipping']}。" if result["shipping"] else "暂未查到物流更新。")
            if result["carrier"]:
                fields.append(f"承运商为{result['carrier']}。")
            return reply("".join(fields))

        if not results:
            return call("list_orders")
        orders = results[-1]
        selected = re.search(r"当前会话已选订单为 ([^。]+)", messages[0]["content"])
        named = [item for item in orders if item["title"] in message or item["id"] in message]
        matches = named or [item for item in orders if selected and item["id"] == selected[1]]
        if len(matches) != 1:
            matches = orders
        if len(matches) != 1:
            return reply("找到多笔候选，请先选择订单，再补充要退的件数。" if matches and action == "draft_partial_return"
                         else "请选择这次要查询的订单。" if matches else "当前客户暂无可查询的订单。")
        order_id = matches[0]["id"]
        if action == "draft_partial_return":
            reason = re.search(r"(?:原因[是：:]?|因为)[：:\s]*(.+)", message)
            args = {"order_id": order_id, "quantity": quantity,
                    "reason": reason[1].strip("。！ ") if reason else "客户申请退货"}
            if matches[0].get("line_id"):
                args["line_id"] = matches[0]["line_id"]
            return call(action, **args)
        if action == "draft_ticket":
            reason = re.search(r"(?:原因[是：:]?|因为)[：:\s]*(.+)", message)
            if not reason:
                return reply("请补充申请原因，例如「申请售后，原因是拉链卡住」。")
            return call(action, order_id=order_id, reason=reason[1].strip("。！ "))
        return call(action, order_id=order_id)

    return complete


class WebSession:
    def __init__(self, customer, complete):
        self.customer = customer
        self.marker = secrets.token_urlsafe(16)
        self.active = True
        self.lock = Lock()
        self.business = Session(None, customer)
        self.conversation = Conversation(self.business, complete)
        self.timeline = []
        self.retry_message = None
        self.comparison = None

    @contextmanager
    def open(self, database):
        with self.lock:
            if not self.active:
                raise ValueError("会话已切换，请刷新页面。")
            with closing(sqlite3.connect(database)) as db:
                db.row_factory = sqlite3.Row
                self.business.db = db
                try:
                    yield
                finally:
                    self.business.db = None

    def record(self, role, text, **details):
        self.timeline.append({
            "role": role, "text": text, "at": datetime.now(timezone.utc).isoformat(), **details,
        })

    def state(self):
        selected = self.business.selected_order
        return {
            "session": self.marker,
            "customer": self.customer,
            "customer_name": CUSTOMERS[self.customer],
            "orders": self.business.call("list_orders", {}),
            "selected_order": selected,
            "shipment": logistics.view(self.business.db, selected) if selected else None,
            "delivery_updates": logistics.customer_updates(self.business.db, self.customer),
            "catalog": self.business.call("list_products", {}),
            "comparison": self.comparison,
            "draft": self.conversation.draft,
            "timeline": self.timeline.copy(),
            "can_retry": self.retry_message is not None,
        }

    def _send(self, message):
        result = self.conversation.run_turn(message)
        failed = result["status"] == "retry"
        self.retry_message = message if failed else None
        for receipt in result["receipts"]:
            if receipt["tool"] == "compare_products" and "products" in receipt["result"]:
                self.comparison = receipt["result"]
        self.record("agent", result["message"], receipts=result["receipts"], failed=failed)

    def act(self, payload):
        action = payload.get("action")
        if action == "send":
            message = require_text(payload, "message", 1500)
            self.record("customer", message)
            self._send(message)
        elif action == "retry":
            if self.retry_message is None:
                raise ValueError("当前没有待重试的消息。")
            self._send(self.retry_message)
        elif action == "select":
            order_id = require_text(payload, "order_id")
            result = self.conversation.select_order(order_id)
            item = result["receipts"][0]["result"]
            self.retry_message = None
            self.record("system", f"已选择 {item['title']}（{order_id}）", receipts=result["receipts"])
        elif action == "progress":
            order_id = require_text(payload, "order_id")
            result = self.conversation.check_progress(order_id)
            text = f"工单 #{result['id']} · {result['status']}" if "id" in result else result["status"]
            self.record("system", text, receipts=[{"tool": "progress", "result": result}])
        elif action == "compare_products":
            self.comparison = self.conversation.compare_products(require_text(payload, "first"), require_text(payload, "second"))
            self.record("system", "已查询两款商品的目录资料。", receipts=[{"tool": "compare_products", "result": self.comparison}])
        elif action in ("refresh_shipment", "report_missing", "confirm_received"):
            order_id = require_text(payload, "order_id")
            if action == "refresh_shipment":
                result = self.conversation.check_shipment(order_id)
                text = result.get("dispute") or result.get("followup") or result["status"]
            else:
                result = self.conversation.update_delivery_dispute(order_id, confirm=action == "confirm_received")
                text = result["dispute"]
            self.record("system", text, receipts=[{"tool": "shipment_timeline", "result": result}])
        elif action == "cancel":
            self.conversation.cancel(require_text(payload, "draft_id"))
            self.record("system", "已取消这份售后草稿。")
        elif action == "revise_partial":
            result = self.conversation.revise_partial(require_text(payload, "draft_id"), payload.get("quantity"))
            self.record("system", "已重新核算退货草稿。", receipts=[{"tool": "draft_partial_return", "result": result}])
        elif action == "withdraw":
            ticket_id = payload.get("ticket_id")
            if type(ticket_id) is not int or ticket_id < 1:
                raise ValueError("请选择要撤销的申请。")
            receipt = self.conversation.withdraw(ticket_id)
            progress = self.business.call("progress", {"order_id": receipt["order_id"]})
            self.record("system", f"申请 #{ticket_id} 已撤销。", receipts=[{"tool": "progress", "result": progress}])
            return receipt
        elif action == "confirm":
            draft_id = require_text(payload, "draft_id")
            draft = self.conversation.draft
            new_confirmation = draft is not None and draft["id"] == draft_id
            before = None
            if new_confirmation:
                before = self.business.call("progress", {"order_id": draft["order_id"]})
            receipt = self.conversation.confirm(draft_id)
            if new_confirmation:
                after = self.business.call("progress", {"order_id": receipt["order_id"]})
                self.record(
                    "system", f"已提交工单 #{receipt['id']} · {receipt['status']}",
                    receipts=[{"tool": "confirm", "result": receipt}],
                    ticket_change={
                        "before": len(before["applications"]) if "applications" in before else int("id" in before),
                        "after": len(after["applications"]) if "applications" in after else 1,
                    },
                )
            return receipt
        else:
            raise ValueError("无法识别此操作。")
        return None


def require_text(payload, name, limit=128):
    value = payload.get(name)
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise ValueError("请检查填写的内容后重试。")
    return value.strip()


class AftercareServer(ThreadingHTTPServer):
    def __init__(self, port, database, live=False, merchant_shop=None):
        self.database = database
        self.live = live
        self.merchant_shop = merchant_shop
        self.complete = model_completion_from_env(retry_transient=True) if live else None
        self.sessions = {}
        self.sessions_lock = Lock()
        super().__init__(("127.0.0.1", port), Handler)

    def find_session(self, token):
        with self.sessions_lock:
            return self.sessions.get(token)

    def new_session(self, customer, old_token=None):
        token = secrets.token_urlsafe(32)
        session = WebSession(customer, self.complete if self.live else offline_model())
        with self.sessions_lock:
            if old_token:
                self.sessions.pop(old_token).active = False
            self.sessions[token] = session
        return token, session


class Handler(BaseHTTPRequestHandler):
    cookie_name = COOKIE

    def _valid_host(self):
        return self.headers.get("Host") in {
            f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}",
        }

    def _reply(self, status, body, content_type, token=None, *, attachment=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        if token:
            self.send_header("Set-Cookie", f"{self.cookie_name}={token}; Path=/; HttpOnly; SameSite=Strict")
        if attachment:
            self.send_header("Content-Disposition", attachment)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status, payload, token=None):
        self._reply(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                    "application/json; charset=utf-8", token)

    def _read_json(self):
        if self.headers.get_content_type() != "application/json":
            raise ValueError("请从售后网页发起操作。")
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 < length <= 16384:
            raise ValueError("请求内容过长或为空。")
        data = json.loads(self.rfile.read(length))
        if not isinstance(data, dict):
            raise ValueError("请求格式不正确。")
        return data

    def _token(self):
        try:
            cookie = SimpleCookie(self.headers.get("Cookie", ""))
            return cookie[self.cookie_name].value if self.cookie_name in cookie else None
        except CookieError:
            return None

    def do_GET(self):
        if not self._valid_host():
            return self._json(403, {"error": "请从本机地址打开售后网页。"})
        request = urlsplit(self.path)
        path = request.path
        assets = MERCHANT_STATIC if self.server.merchant_shop else STATIC
        if path in assets:
            file, content_type = assets[path]
            return self._reply(200, (ASSETS / file).read_bytes(), content_type)
        if path == "/favicon.ico":
            return self._reply(204, b"", "image/x-icon")
        if self.server.merchant_shop:
            if path != "/api/merchant" or request.query:
                return self._json(404, {"error": "此入口仅提供当前店铺的简报。"})
            try:
                return self._json(200, read_merchant_summary(self.server.database, self.server.merchant_shop))
            except (ValueError, sqlite3.Error):
                return self._json(503, {"error": "店铺简报暂时不可用，请刷新重试。"})
        if path != "/api/state":
            return self._json(404, {"error": "没有这个页面。"})
        token = self._token()
        session = self.server.find_session(token)
        new_token = None
        if session is None:
            new_token, session = self.server.new_session("demo")
        try:
            with session.open(self.server.database):
                state = session.state()
        except ValueError as error:
            return self._json(409, {"error": str(error)})
        except sqlite3.Error:
            return self._json(503, {"error": "订单库暂时不可用，请刷新重试。"})
        return self._json(200, {"state": state, "mode": "live" if self.server.live else "offline"}, new_token)

    def do_POST(self):
        origin = self.headers.get("Origin")
        if not self._valid_host() or (origin and origin != f"http://{self.headers['Host']}"):
            return self._json(403, {"error": "请从本机售后网页发起操作。"})
        if self.server.merchant_shop:
            return self._json(405, {"error": "商家简报为只读。"})
        path = urlsplit(self.path).path
        if path not in ("/api/action", "/api/session"):
            return self._json(404, {"error": "没有这个操作。"})
        token = self._token()
        session = self.server.find_session(token)
        if session is None:
            return self._json(409, {"error": "会话已过期，请刷新页面。"})
        try:
            data = self._read_json()
            with session.open(self.server.database):
                if data.get("session") != session.marker:
                    raise ValueError("会话已切换，请刷新页面。")
                if path == "/api/session":
                    customer = require_text(data, "customer")
                    if customer not in CUSTOMERS:
                        raise ValueError("请选择页面中的演示客户。")
                    new_token, new_session = self.server.new_session(customer, token)
                    new_session.business.db = session.business.db
                    try:
                        state = new_session.state()
                    finally:
                        new_session.business.db = None
                    return self._json(200, {"state": state}, new_token)
                receipt = session.act(data)
                state = session.state()
        except (ValueError, UnicodeError) as error:
            return self._json(409, {"error": str(error)})
        except sqlite3.Error:
            return self._json(503, {"error": "订单库暂时不可用，请重试。"})
        return self._json(200, {"state": state, "receipt": receipt})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path(".local/web-demo.sqlite"))
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--live", action="store_true", help="use the locally configured model endpoint")
    parser.add_argument("--partial-demo", action="store_true", help="seed synthetic P1 orders")
    parser.add_argument("--logistics-demo", action="store_true", help="seed synthetic P2 logistics")
    parser.add_argument("--catalog-demo", action="store_true", help="seed synthetic P3 catalog and orders")
    parser.add_argument("--merchant-demo", choices=catalog.SHOPS, help="serve the bound shop's read-only demo brief")
    args = parser.parse_args()
    if args.merchant_demo:
        if args.live or args.partial_demo or args.logistics_demo or args.catalog_demo:
            parser.error("商家简报须独立启动，请先初始化 P3 演示数据库")
        read_merchant_summary(args.db, args.merchant_demo)
        mode = "商家只读演示"
    else:
        new_db = not args.db.exists()
        args.db.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(args.db)) as db:
            setup(db)
            if new_db:
                demo(db)
            if args.partial_demo:
                partial.seed(db)
            if args.logistics_demo:
                logistics.seed(db)
            if args.catalog_demo:
                catalog.seed(db)
        mode = "真实模型" if args.live else "离线演示"
    with AftercareServer(args.port, args.db, args.live, args.merchant_demo) as server:
        print(f"售后网页 http://127.0.0.1:{server.server_port}，{mode}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, sqlite3.Error) as error:
        raise SystemExit(str(error))
