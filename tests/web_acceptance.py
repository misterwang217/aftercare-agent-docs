"""Exercise the offline web UI and verify its SQLite result."""

import argparse
import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def terminal(database):
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        orders = db.execute("SELECT id,customer FROM orders ORDER BY id").fetchall()
        assert orders == [("T101", "demo"), ("T102", "demo"), ("T201", "other")]
        tickets = db.execute("SELECT id,order_id,reason,status FROM tickets ORDER BY id").fetchall()
        return tickets, db.execute("SELECT count(*) FROM ledger").fetchone()[0]


def operator(database, *args):
    cli = Path(__file__).resolve().parents[1] / "src" / "aftercare.py"
    return subprocess.run(
        [sys.executable, "-X", "utf8", str(cli), "--db", str(database), "finance", *args],
        encoding="utf-8", capture_output=True, check=False,
    )


def run(browser, root, database, evidence):
    context = browser.new_context(viewport={"width": 1440, "height": 1000})
    page = context.new_page()
    log = []
    page.on("pageerror", lambda error: log.append(f"pageerror: {error}"))
    page.on("console", lambda entry: log.append(f"{entry.location['url']} {entry.text}") if entry.type == "error" else None)
    address = root.rstrip("/")
    page.goto(address, wait_until="networkidle")

    def state():
        return context.request.get(f"{address}/api/state").json()["state"]

    def request(session, name, **data):
        return context.request.post(f"{address}/api/action", data={"session": session, "action": name, **data})

    def send(text):
        message = page.get_by_role("textbox", name="客户消息")
        message.fill(text)
        page.get_by_role("button", name="发送", exact=True).click()
        expect(page.get_by_role("button", name="发送", exact=True)).to_be_enabled()

    def select(item, order_id):
        node = page.get_by_role("button", name=f"选择订单 {item} {order_id}")
        node.click()
        expect(node).to_have_attribute("aria-pressed", "true")

    def draft(reason):
        send(f"我要为背包申请售后，原因是{reason}。")
        expect(page.get_by_role("heading", name="核对售后草稿")).to_be_visible()
        expect(page.locator("#draft-reason")).to_have_text(reason)
        return state()["draft"]["id"]

    try:
        expect(page.get_by_text("离线演示", exact=True)).to_be_visible()
        expect(page.get_by_role("button", name="选择订单 背包 T102")).to_be_visible()
        page.screenshot(path=evidence / "01-desktop.png", full_page=True)
        original = state()["session"]
        assert terminal(database) == ([], 0)

        page.get_by_role("button", name="查询物流", exact=True).click()
        listing = page.locator('[data-tool="list_orders"]').first
        expect(listing).to_contain_text("T101")
        expect(listing).to_contain_text("T102")
        expect(page.get_by_role("log")).to_contain_text("请选择这次要查询的订单。")
        assert terminal(database) == ([], 0)

        select("背包", "T102")
        expect(page.locator("#shipping-detail")).to_contain_text("运输中")
        page.get_by_role("button", name="申请售后", exact=True).click()
        expect(page.get_by_role("textbox", name="客户消息")).to_have_value("我要为 T102 申请售后，原因是")
        cancelled = draft("第一次申请")
        page.reload(wait_until="networkidle")
        expect(page.locator("#draft-reason")).to_have_text("第一次申请")
        page.get_by_role("button", name="取消草稿", exact=True).click()
        expect(page.get_by_role("log")).to_contain_text("已取消这份售后草稿")
        expect(page.locator("#draft")).to_be_hidden()
        assert request(original, "confirm", draft_id=cancelled).status == 409
        assert terminal(database) == ([], 0)

        switched = draft("第二次申请")
        select("咖啡杯", "T101")
        expect(page.locator("#shipping-detail")).to_contain_text("暂无物流更新")
        expect(page.locator("#draft")).to_be_hidden()
        assert request(original, "confirm", draft_id=switched).status == 409
        assert terminal(database) == ([], 0)

        select("背包", "T102")
        confirmed = draft("拉链卡住")
        page.screenshot(path=evidence / "02-confirmation.png", full_page=True)
        page.get_by_role("button", name="确认提交", exact=True).click()
        receipt = page.locator('[data-tool="confirm"]')
        expect(receipt).to_contain_text("工单 #1")
        expect(receipt).to_contain_text("待人工复核")
        expected_ticket = [(1, "T102", "拉链卡住", "待人工复核")]
        assert terminal(database) == (expected_ticket, 0)
        replay = request(original, "confirm", draft_id=confirmed)
        assert replay.ok and replay.json()["receipt"]["id"] == 1
        expect(receipt).to_have_count(1)
        assert terminal(database) == (expected_ticket, 0)

        page.reload(wait_until="networkidle")
        expect(receipt).to_contain_text("工单 #1")
        page.get_by_role("button", name="查询工单进度", exact=True).click()
        expect(page.locator('[data-tool="progress"]').first).to_contain_text("待人工复核")
        (evidence / "demo-state.json").write_text(json.dumps(state(), ensure_ascii=False, indent=2), encoding="utf-8")
        page.screenshot(path=evidence / "03-retrieved.png", full_page=True)

        page.get_by_label("会话身份").select_option("other")
        expect(page.get_by_role("button", name="选择订单 文具 T201")).to_be_visible()
        expect(page.get_by_role("button", name="选择订单 背包 T102")).to_have_count(0)
        expect(receipt).to_have_count(0)
        expect(page.get_by_role("log")).not_to_contain_text("拉链卡住")
        other = state()["session"]
        assert other != original
        assert request(other, "select", order_id="T102").status == 409
        assert request(other, "progress", order_id="T102").status == 409
        assert request(original, "progress", order_id="T102").status == 409
        assert context.request.post(
            f"{address}/api/action", headers={"Origin": "http://example.test"},
            data={"session": other, "action": "progress", "order_id": "T201"},
        ).status == 403

        page.get_by_label("会话身份").select_option("demo")
        expect(page.get_by_role("button", name="选择订单 背包 T102")).to_be_visible()
        select("背包", "T102")
        page.get_by_role("button", name="查询工单进度", exact=True).click()
        expect(page.locator('[data-tool="progress"]')).to_contain_text("工单 #1")
        send("模拟超时")
        expect(page.get_by_role("button", name="重试此消息")).to_be_visible()
        expect(page.get_by_role("log")).to_contain_text("本轮未完成，请重试")
        assert terminal(database) == (expected_ticket, 0)
        page.get_by_role("button", name="重试此消息").click()
        expect(page.get_by_role("log")).to_contain_text("已恢复，可以继续")
        expect(page.get_by_role("button", name="重试此消息")).to_be_hidden()
        assert terminal(database) == (expected_ticket, 0)

        marker = state()["session"]
        assert request(marker, "refund", ticket=1).status == 409
        premature = operator(database, "refund", "1")
        assert premature.returncode != 0 and "工单尚未批准" in premature.stderr
        assert terminal(database) == (expected_ticket, 0)
        approval = operator(database, "approve", "1")
        assert approval.returncode == 0, approval.stderr
        approved = json.loads(approval.stdout)
        assert approved == {
            "ticket": 1, "order_id": "T102", "status": "已批准", "amount": "129.00", "currency": "CNY",
        }
        assert terminal(database) == ([(1, "T102", "拉链卡住", "已批准")], 0)
        page.get_by_role("button", name="查询工单进度", exact=True).click()
        progress = page.locator('[data-tool="progress"]').first
        expect(progress).to_contain_text("已批准")

        refunded = []
        for _ in range(2):
            result = operator(database, "refund", "1")
            assert result.returncode == 0, result.stderr
            refunded.append(json.loads(result.stdout))
            assert terminal(database) == ([(1, "T102", "拉链卡住", "模拟退款已登记")], 1)
        assert refunded[0] == refunded[1] == {**approved, "status": "模拟退款已登记"}
        report_result = operator(database, "report")
        assert report_result.returncode == 0, report_result.stderr
        report = json.loads(report_result.stdout)
        assert report == [{
            "id": 1, "order_id": "T102", "status": "模拟退款已登记", "paid": "129.00",
            "approved_amount": "129.00", "approval_currency": "CNY", "refund_amount": "129.00",
        }]
        page.reload(wait_until="networkidle")
        page.get_by_role("button", name="查询工单进度", exact=True).click()
        expect(progress).to_contain_text("模拟退款已登记")
        expect(progress).to_contain_text("登记金额 129.00 元")
        page.screenshot(path=evidence / "05-refund.png", full_page=True)
        finance_trace = {
            "before_approval": {"ledger_count": 0, "error": premature.stderr.strip()},
            "approval": approved,
            "refund_calls": refunded,
            "report": report,
            "refreshed_customer_receipt": state()["timeline"][-1]["receipts"][0],
        }
        (evidence / "finance-state.json").write_text(
            json.dumps(finance_trace, ensure_ascii=False, indent=2), encoding="utf-8",
        )
        page.get_by_label("会话身份").select_option("other")
        expect(page.get_by_role("button", name="选择订单 文具 T201")).to_be_visible()
        expect(progress).to_have_count(0)
        assert request(state()["session"], "progress", order_id="T102").status == 409
        assert not log, log

        mobile = browser.new_context(viewport={"width": 390, "height": 844})
        try:
            small = mobile.new_page()
            small.goto(address, wait_until="networkidle")
            expect(small.get_by_role("button", name="选择订单 背包 T102")).to_be_visible()
            assert small.evaluate("document.documentElement.scrollWidth === window.innerWidth")
            small.screenshot(path=evidence / "04-mobile.png", full_page=True)
        finally:
            mobile.close()
        print("通过：选单、缺物流、取消、旧确认失效、建单、重复确认、刷新、客户隔离、超时重试及移动布局")
        print("通过：T102 审批前、批准后均 0 笔退款；登记及重试后均 1 笔，129.00 CNY")
        print("通过：原客户刷新可查模拟退款，其他客户无法读取；浏览器控制台无错误")
    except Exception:
        page.screenshot(path=evidence / "failure.png", full_page=True)
        raise
    finally:
        (evidence / "browser.log").write_text("\n".join(log) or "无浏览器控制台错误\n", encoding="utf-8")
        context.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8765")
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", headless=True)
        try:
            run(browser, args.url, args.db, args.output)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
