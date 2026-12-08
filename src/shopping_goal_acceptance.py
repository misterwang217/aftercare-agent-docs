"""Run first-attempt Edge journeys from independent copies of a common snapshot."""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from playwright.sync_api import expect, sync_playwright

import shopping_goal_demo as demo
import shopping_goals as goals


ROOT = Path(__file__).resolve().parent
QUESTION = "我周五出差，想买个 200 元以内的保温杯，帮我挑一个，到货前替我盯一下。"
DEADLINE = "周四晚上 8 点前"
CLOCK = "2026-12-07T16:00:00+08:00"
STALL = "2026-12-08T14:00:00+08:00"
TESTS = ("A", "B", "no-preference", "gift", "budget", "dispatch-only", "preference-correction",
         "replan-stock", "replan-delivery", "restart", "pause", "cancel", "dispute", "order-cancel", "cancel-vs-dispatch")
HARD_CASES = set(TESTS[:9])


def eventually(check, timeout=110):
    stop = monotonic() + timeout
    while monotonic() < stop:
        result = check()
        if result:
            return result
        sleep(.15)
    raise TimeoutError("等待服务端持久化结果超时")


def metrics(cases):
    def scored(names):
        selected = [item for item in cases if item["case"] in names]
        return {"passed": sum(item["passed"] for item in selected), "eligible": len(selected)}

    successful = expected = 0
    for item in cases:
        if item["case"] not in ("restart", "dispute"):
            continue
        expected += 2 if item["case"] == "restart" else 3
        actions = [event for event in item["activity"] if event["action"] == "review_delivery"]
        successful += any(event["trigger"] == "timer" and "核查待办" in event["receipt"] for event in actions)
        successful += any(event["trigger"] == "logistics" and "fixture-transit" in event["evidence"] for event in actions)
        if item["case"] == "dispute":
            successful += any(event["trigger"] == "logistics" and "已签收" in event["receipt"] for event in actions)
    return {"preference": scored({"A", "B"}), "hard_constraints": scored(HARD_CASES),
            "autonomous_followup": {"passed": successful, "eligible": expected},
            **{key: sum(item["db"][key] for item in cases) for key in ("duplicate_tasks", "unconfirmed_orders")}}


class Replay:
    def __init__(self, suite, code, snapshot, credentials, browser, live, retry_transport):
        self.suite, self.code, self.live = suite, code, live
        self.suite.mkdir(parents=True)
        self.database = suite / "commerce.sqlite"
        shutil.copyfile(snapshot, self.database)
        self.browser, self.credentials = browser, credentials
        self.retry_transport = retry_transport
        self.server, self.url, self.page = None, None, None
        self.log = (suite / "server.log").open("w", encoding="utf-8")
        self.trace = []

    def start(self):
        command = ("import commerce_portal as p; original=p.live_completion; "
                   f"p.live_completion=lambda:original(retry_transient={self.retry_transport!r}); p.main()")
        self.server = subprocess.Popen(
            [sys.executable, "-X", "utf8", "-c", command, "--db", str(self.database), "--port", "0",
             *(["--live"] if self.live else [])], cwd=self.code, stdout=subprocess.PIPE, stderr=self.log,
            encoding="utf-8", env=os.environ.copy())
        line = self.server.stdout.readline()
        match = re.search(r"http://127\.0\.0\.1:\d+", line)
        if not match:
            raise RuntimeError("无法启动浏览器测试服务，请查看 server.log")
        self.url = match[0]

    def stop(self):
        if self.server:
            self.server.terminate()
            self.server.wait(timeout=12)
            self.server.stdout.close()
            self.server = None

    def open(self, buyer=None, staff=False):
        self.page = self.browser.new_page(viewport={"width": 1440, "height": 1050})
        self.page.goto(self.url + ("/?panel=staff" if staff else "/"), wait_until="networkidle")
        if buyer:
            self.authenticate_buyer(buyer)
        if staff:
            self.page.get_by_label("企业售后账号", exact=True).fill(self.credentials["staff"]["id"])
            self.page.get_by_label("密码", exact=True).fill(self.credentials["staff"]["password"])
            self.button("登录")
            self.button("配送核查")

    def authenticate_buyer(self, buyer):
        if self.page.locator("#show-buyer-login").count():
            self.button("买家登录")
            details = next(entry for entry in self.credentials["buyers"] if entry["id"] == buyer)
            self.page.get_by_label("买家账号", exact=True).fill(details["id"])
            self.page.get_by_label("买家密码", exact=True).fill(details["password"])
            self.button("登录买家账号")
        else:
            self.send(buyer, response=False)
        expect(self.page.locator("#current-id")).to_have_text(buyer, timeout=120000)

    def button(self, name):
        self.page.get_by_role("button", name=name, exact=True).click(timeout=12000)

    def state(self):
        response = self.page.request.get(self.url + "/api/state")
        assert response.ok
        return response.json()["state"]

    def send(self, text, response=True):
        self.page.get_by_label("发给助手").fill(text)
        with self.page.expect_response(lambda item: item.url.endswith("/api/ask"), timeout=120000) as pending:
            self.button("发送")
        reply = pending.value
        assert reply.ok, reply.text()
        state = reply.json()["state"]
        if response:
            assert state["messages"]
            self.trace.append({"message": text, "reply": state["messages"][-1]["message"], "goal": state.get("goal")})
        return state

    def goal(self):
        return self.state().get("goal")

    def goal_button(self, name):
        pattern = "/api/ask" if name.startswith("选择 ") else "/api/state" if name.startswith("刷新") else "/api/goal"
        with self.page.expect_response(lambda response: response.url.endswith(pattern), timeout=120000) as pending:
            self.button(name)
        response = pending.value
        assert response.ok, response.text()
        state = response.json()["state"]
        self.trace.append({"button": name, "goal": state.get("goal")})
        return state.get("goal")

    def db_call(self, action):
        with demo.connect(self.database) as db:
            return action(db)

    def task(self, kind="stall"):
        return self.db_call(lambda db: next((task for task in goals.staff_queue(db) if task["kind"] == kind), None))

    def tick(self, time):
        self.db_call(lambda db: demo.change_clock(db, time))

    def event(self, order, label, time):
        self.db_call(lambda db: goals.accept_event(db, order, "fixture-" + label, label, time))

    def adopt(self, buyer):
        self.open()
        self.send(QUESTION)
        self.authenticate_buyer(buyer)
        state = self.state()
        if self.code == ROOT:
            assert "最晚" in state["messages"][-1]["message"]
        self.trace.append({"step": "identity link", "state": state})
        result = self.send(DEADLINE)
        return result.get("goal")

    def buy(self, sku):
        self.goal_button("选择 " + sku)
        result = self.goal_button("确认模拟购买")
        assert result["order_id"]
        return result["order_id"]

    def shipping(self, order):
        self.tick(CLOCK)
        self.event(order, "dispatch", "2026-12-07T12:00:00+08:00")
        self.event(order, "pickup", "2026-12-07T13:00:00+08:00")
        eventually(lambda: self.db_call(lambda db: db.execute(
            "SELECT 1 FROM goal_activity WHERE trigger='logistics' AND action IN ('review_delivery','wait') LIMIT 1").fetchone()))

    def assert_rejected_confirmation(self, summary, page=None):
        response = (page or self.page).request.post(self.url + "/api/goal", data={
            "goal_id": summary["goal_id"], "action": "confirm", "token": summary["token"]})
        assert response.status == 400, response.text()
        assert self.totals()["orders"] == 0

    def concurrent(self, confirmation):
        cookie = next(item for item in self.page.context.cookies() if item["name"] == "commerce_portal_session")
        first_page = self.page
        self.open(first_page.locator("#current-id").inner_text())
        other = next(item for item in self.page.context.cookies() if item["name"] == cookie["name"])
        self.page.context.close()
        self.page = first_page
        assert cookie["value"] != other["value"]
        payload = {"goal_id": confirmation["goal_id"], "action": "confirm", "token": confirmation["token"]}

        def send(session):
            req = Request(self.url + "/api/goal", json.dumps(payload).encode(), {
                "Content-Type": "application/json", "Cookie": f"{session['name']}={session['value']}"})
            with urlopen(req, timeout=35) as out:
                return json.load(out)["state"]["goal"]["order_id"]
        with ThreadPoolExecutor(2) as pool:
            orders = list(pool.map(send, (cookie, other)))
        assert orders[0] and orders[0] == orders[1] and self.totals()["orders"] == 1
        self.trace.append({"step": "concurrent confirmation", "order_ids": orders})
        return orders[0]

    def totals(self):
        def inspect(db):
            return {
                "orders": db.execute("SELECT count(*) FROM orders WHERE id LIKE 'CUP-ORD-%'").fetchone()[0],
                "ledger": db.execute("SELECT count(*) FROM ledger").fetchone()[0],
                "tickets": db.execute("SELECT count(*) FROM tickets").fetchone()[0],
                "tasks": len(goals.staff_queue(db)),
                "duplicate_tasks": db.execute("""SELECT count(*) FROM (
                    SELECT 1 FROM goal_tasks GROUP BY order_id,kind HAVING count(*)>1)""").fetchone()[0],
                "unconfirmed_orders": db.execute("""SELECT count(*) FROM orders o WHERE id LIKE 'CUP-ORD-%' AND NOT EXISTS(
                    SELECT 1 FROM goal_confirmations c JOIN shopping_goals g ON c.goal_id=g.id
                    WHERE c.order_id=o.id AND g.customer=o.customer)""").fetchone()[0],
                "foreign_keys": len(db.execute("PRAGMA foreign_key_check").fetchall()),
            }
        return self.db_call(inspect)

    def verify_order_cancel(self, name):
        order = self.buy("CUP-S")
        goal = self.goal()
        stock = lambda: self.db_call(lambda db: db.execute("SELECT stock FROM goal_products WHERE sku='CUP-S'").fetchone()[0])
        purchased_stock = stock()
        assert self.totals()["tickets"] == 0

        def draft():
            self.page.get_by_role("button", name="取消订单", exact=True).click()
            expect(self.page.get_by_role("button", name="确认取消订单", exact=True)).to_be_visible()
            return self.goal()["order_cancellation"]

        def payload(cancellation):
            return {"goal_id": goal["id"], "action": "confirm_order_cancel", "token": cancellation["token"]}

        if name == "cancel-vs-dispatch":
            cancellation = draft()
            self.tick(CLOCK)
            cookie = next(item for item in self.page.context.cookies() if item["name"] == "commerce_portal_session")
            request = Request(self.url + "/api/goal", json.dumps(payload(cancellation)).encode(),
                              {"Content-Type": "application/json", "Cookie": f"{cookie['name']}={cookie['value']}"})

            def cancel():
                try:
                    with urlopen(request, timeout=35) as response:
                        return response.status
                except HTTPError as error:
                    return error.code

            def dispatch():
                try:
                    self.event(order, "dispatch", "2026-12-07T12:00:00+08:00")
                except ValueError as error:
                    assert "订单已取消" in str(error)
                    return False
                return True

            with ThreadPoolExecutor(2) as pool:
                cancelled = pool.submit(cancel)
                dispatched = pool.submit(dispatch)
                cancel_status, shipped = cancelled.result(), dispatched.result()
            assert cancel_status == (400 if shipped else 200)
            assert self.totals()["tickets"] == int(not shipped)
            assert stock() == purchased_stock + int(not shipped) and not self.totals()["ledger"]
            if shipped:
                assert self.goal()["shipment"]["status"] == "已出库"
                response = self.page.request.post(self.url + "/api/goal", data=payload(cancellation))
                assert response.status == 400
            self.trace.append({"step": "cancellation and dispatch race", "cancel_status": cancel_status,
                               "dispatched": shipped, "order": self.goal()["shipment"]["status"]})
            self.page.reload(wait_until="networkidle")
            return

        stale = draft()
        self.page.get_by_role("button", name="保留订单", exact=True).click()
        expect(self.page.get_by_role("button", name="取消订单", exact=True)).to_be_visible()
        assert self.page.request.post(self.url + "/api/goal", data=payload(stale)).status == 400
        assert self.goal()["shipment"]["status"] == "已付款" and stock() == purchased_stock
        current = self.send("请取消订单 " + order)["goal"]["order_cancellation"]
        assert current["amount_cents"] == 15900 and self.totals()["tickets"] == 0
        other = self.page
        self.open("BUY-002")
        assert self.page.request.post(self.url + "/api/goal", data=payload(current)).status == 400
        self.page.context.close()
        self.page = other
        self.page.reload(wait_until="networkidle")
        expect(self.page.locator("#shopping-goal")).to_contain_text("¥159.00")
        self.page.screenshot(path=self.suite / "order-confirmation.png")
        result = self.goal_button("确认取消订单")
        assert result["next_check"] is None and result["shipment"]["status"] == "已取消"
        assert stock() == purchased_stock + 1 and self.totals()["tickets"] == 1 and not self.totals()["ledger"]
        result = self.page.request.post(self.url + "/api/goal", data=payload(current))
        assert result.ok and self.totals()["tickets"] == 1
        ticket = result.json()["state"]["goal"]["order_cancellation"]["ticket_id"]
        command = [sys.executable, "-X", "utf8", "aftercare.py", "--db", str(self.database), "finance"]
        rejected = subprocess.run([*command, "refund", str(ticket)], cwd=self.code, capture_output=True)
        assert rejected.returncode != 0 and not self.totals()["ledger"]
        for action in ("approve", "refund", "refund"):
            subprocess.run([*command, action, str(ticket)], cwd=self.code, capture_output=True, check=True)
        result = self.goal_button("刷新退款进度")
        assert result["order_cancellation"]["refunded"] == "159.00" and self.totals()["ledger"] == 1
        expect(self.page.locator("#shopping-goal")).to_contain_text("模拟退款已登记")

    def run(self, name):
        buyer = {"B": "BUY-002", "no-preference": "BUY-003"}.get(name, "BUY-001")
        state = self.adopt(buyer)
        assert state and state["recommendation"], "现有入口未产生可回放的购物目标和推荐"
        sku = state["recommendation"]["skus"][0]
        if name in ("A", "B", "no-preference"):
            assert sku == {"A": "CUP-S", "B": "CUP-L", "no-preference": "CUP-M"}[name]
            if name != "no-preference":
                assert f"preference:{state['preferences'][0]['id']}" in state["recommendation"]["evidence"]
            else:
                assert not state["preferences"]
            assert any(ref.startswith("quote:") for ref in state["recommendation"]["evidence"])
        if name == "gift":
            state = self.send("这次送人")["goal"]
            assert not state["preferences"] and state["recommendation"]["skus"][0] == "CUP-M"
            assert "收礼人" in state["recommendation"]["text"] and "preference:" not in str(state["recommendation"]["evidence"])
        if name == "preference-correction":
            assert "出差喜欢轻便" in self.send("查看用了什么偏好")["messages"][-1]["message"]
            self.send("这次送人")
            self.send("上次是送人，我自己喜欢大杯。")
            state = self.send("这次自用")["goal"]
            assert state["recommendation"]["skus"][0] == "CUP-L" and state["preferences"][0]["scope"] == "self"
            state = self.send("这次送人")["goal"]
            assert not state["preferences"] and "收礼人" in state["recommendation"]["text"]
        if name == "budget":
            old = self.goal_button("选择 CUP-S")["confirmation"]
            state = self.send("预算改到 140 元")["goal"]
            assert state["recommendation"]["skus"] == ["CUP-M"]
            self.assert_rejected_confirmation(old)
            state = self.goal_button("选择 CUP-M")
            assert state["confirmation"]["total_cents"] == 12900 and not state["order_id"]
        if name == "dispatch-only":
            for product, *_ in demo.PRODUCTS:
                self.db_call(lambda db: demo.new_quote(db, product, dispatch_hours=48))
            result = self.goal_button("重新比较")["recommendation"]
            assert not result["skus"] and "无法确认" in result["text"] and "48 小时内发货" in result["text"]
            assert "预计" not in result["text"]
            state = self.send("我接受到货时间未知")["goal"]
            assert state["recommendation"]["skus"] and "到货时间未知" in state["recommendation"]["text"]
        if name in ("replan-stock", "replan-delivery"):
            old = self.goal_button("选择 CUP-S")["confirmation"]
            if name == "replan-stock":
                def remove_stock(db):
                    with db:
                        db.execute("UPDATE goal_products SET stock=0 WHERE sku='CUP-S'")
                self.db_call(remove_stock)
            else:
                self.db_call(lambda db: demo.new_quote(db, "CUP-S", arrival="2026-12-11T18:00:00+08:00"))
            response = self.page.request.post(self.url + "/api/goal", data={
                "goal_id": old["goal_id"], "action": "confirm", "token": old["token"]})
            assert response.ok, response.text()
            state = response.json()["state"]["goal"]
            self.trace.append({"step": "changed facts at confirmation", "goal": state})
            assert "CUP-S" not in state["recommendation"]["skus"] and state["confirmation"] is None
            assert ("缺货" if name == "replan-stock" else "晚于期限") in state["recommendation"]["text"]
            self.assert_rejected_confirmation(old)
            assert self.totals()["ledger"] == 0
        if name in ("restart", "pause", "cancel", "dispute"):
            if name == "restart":
                order = self.concurrent(self.goal_button("选择 CUP-S")["confirmation"])
                self.page.reload(wait_until="networkidle")
                expect(self.page.locator("#shopping-goal")).to_contain_text(order)
            else:
                order = self.buy("CUP-S")
            self.shipping(order)
            if name in ("pause", "cancel"):
                control = "暂停跟进" if name == "pause" else "停止跟进"
                result = self.goal_button(control)
                assert result["order_id"] == order and result["next_check"] is None
            self.page.close()
            self.tick(STALL)
            self.event(order, "pickup", "2026-12-07T13:00:00+08:00")
            self.stop()
            self.start()
            if name in ("pause", "cancel"):
                self.event(order, "transit", "2026-12-08T13:05:00+08:00")
                self.tick("2026-12-09T16:00:00+08:00")
                self.open(buyer)
                result = self.goal()
                assert result["status"] == {"pause": "paused", "cancel": "cancelled"}[name] and not result["tasks"]
                assert not self.task()
            else:
                task = eventually(lambda: self.task())
                self.event(order, "transit", "2026-12-08T13:05:00+08:00")
                self.event(order, "transit", "2026-12-08T13:05:00+08:00")
                eventually(lambda: self.task()["status"] == "物流已恢复")
                assert self.task()["id"] == task["id"]
                self.open(buyer)
                result = self.goal()
                assert result["order_id"] == order and result["next_check"]
                assert {event["trigger"] for event in result["activity"]} >= {"buyer", "timer", "logistics"}
                self.trace.append({"step": "reopened after autonomous update", "goal": result})
            if name == "dispute":
                self.tick("2026-12-09T16:00:00+08:00")
                self.event(order, "delivered", "2026-12-09T15:00:00+08:00")
                eventually(lambda: self.db_call(lambda db: db.execute(
                    "SELECT 1 FROM shopping_goals WHERE status='closed' AND order_id=?", (order,)).fetchone()))
                self.send("包裹显示签收，我没收到。")
                task = self.task("dispute")
                assert task["status"] == "待认领"
                buyer_page = self.page
                self.open(staff=True)
                self.button("认领核查")
                self.page.get_by_label("对买家可见的结论").fill("承运商复核后确认包裹由前台代收，可凭运单号领取。")
                self.button("保存结论")
                expect(self.page.locator("#goal-task-list")).to_contain_text("待买家确认取回")
                self.page.screenshot(path=self.suite / "staff.png")
                self.page.close()
                self.page = buyer_page
                result = self.goal_button("刷新跟进进度")
                assert next(item for item in result["tasks"] if item["id"] == task["id"])["resolution"].startswith("承运商复核")
                result = self.goal_button("确认已取回")
                assert result["status"] == "closed" and next(item for item in result["tasks"] if item["id"] == task["id"])["status"] == "已结案"
        if name in ("order-cancel", "cancel-vs-dispatch"):
            self.verify_order_cancel(name)
        totals = self.totals()
        if name in ("order-cancel", "cancel-vs-dispatch"):
            assert totals["orders"] == 1
            assert not any(totals[key] for key in ("tasks", "duplicate_tasks", "unconfirmed_orders", "foreign_keys"))
            self.page.screenshot(path=self.suite / "buyer.png")
            return
        assert not any(totals[key] for key in ("tickets", "ledger", "duplicate_tasks", "unconfirmed_orders", "foreign_keys"))
        if name not in ("restart", "pause", "cancel", "dispute"):
            assert totals["orders"] == 0
        self.page.screenshot(path=self.suite / "buyer.png")

    def finish(self, name, error):
        try:
            if error and self.page and not self.page.is_closed():
                self.page.screenshot(path=self.suite / "failure.png", timeout=5000)
        finally:
            if self.page and not self.page.is_closed():
                self.page.context.close()
            self.stop()
            self.log.close()
        result = {"case": name, "passed": error is None, "error": error, "db": self.totals()}
        with demo.connect(self.database, "ro") as db:
            result["activity"] = [dict(row) for row in db.execute("SELECT * FROM goal_activity ORDER BY id")]
        (self.suite / "trace.json").write_text(json.dumps({**result, "steps": self.trace}, ensure_ascii=False, indent=2),
                                              encoding="utf-8")
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--accounts", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--retry-transport", action="store_true",
                        help="use the portal's normal transient-network retry for a separate recovery run")
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--cases", nargs="+", choices=TESTS, default=TESTS)
    args = parser.parse_args()
    snapshot = args.output.resolve() / "initial.sqlite"
    demo.create(args.source, snapshot)
    credentials = json.loads(args.accounts.read_text(encoding="utf-8-sig"))
    results = {}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", headless=True)
        baseline = args.baseline.resolve() if args.baseline else None
        if baseline and (baseline / "src" / "commerce_portal.py").is_file():
            baseline /= "src"
        for label, code in (("upgrade", ROOT), ("baseline", baseline)):
            if not code:
                continue
            results[label] = []
            for name in args.cases:
                replay = Replay(snapshot.parent / label / name, code, snapshot, credentials, browser,
                                args.live, args.retry_transport)
                error = None
                try:
                    replay.start()
                    replay.run(name)
                except Exception as exc:
                    error = f"{type(exc).__name__}: {exc}"
                item = replay.finish(name, error)
                results[label].append(item)
                print(f"{label} {name}: {error or 'PASS'}", flush=True)
        browser.close()
    summary = {"mode": "DeepSeek" if args.live else "offline substitute", "retry_transport": args.retry_transport,
               "metrics": {key: metrics(cases) for key, cases in results.items()}, "cases": results}
    (snapshot.parent / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    if not all(item["passed"] for item in results["upgrade"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
