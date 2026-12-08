"""Run the authenticated buyer and staff journeys in Edge against a disposable database."""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def login(page, credentials, staff=False):
    if staff:
        if not page.get_by_label("企业售后账号", exact=True).is_visible():
            page.get_by_role("link", name="企业售后", exact=True).click()
        page.get_by_label("企业售后账号", exact=True).fill(credentials["id"])
        page.get_by_label("密码", exact=True).fill(credentials["password"])
        page.get_by_role("button", name="登录", exact=True).click()
    else:
        if not page.locator("#buyer-login").is_visible():
            page.get_by_role("button", name="买家登录", exact=True).click()
        page.get_by_label("买家账号", exact=True).fill(credentials["id"])
        page.get_by_label("买家密码", exact=True).fill(credentials["password"])
        page.get_by_role("button", name="登录买家账号", exact=True).click()
        expect(page.locator("#current-id")).to_have_text(credentials["id"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--accounts", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    accounts = json.loads(args.accounts.read_text(encoding="utf-8"))
    first, second = accounts["buyers"][:2]
    with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        order = db.execute("""
            SELECT o.id FROM orders o JOIN portal_orders p ON p.order_id=o.id
            WHERE o.customer=? AND o.status='已签收' ORDER BY p.ordered_at DESC LIMIT 1
        """, (first["id"],)).fetchone()[0]
        foreign = db.execute("SELECT id FROM orders WHERE customer=? LIMIT 1", (second["id"],)).fetchone()[0]
        policy_count = db.execute("SELECT count(*) FROM portal_policies").fetchone()[0]

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", headless=True)
        try:
            buyer = browser.new_page(viewport={"width": 1320, "height": 980})
            buyer.goto(args.url, wait_until="networkidle")
            buyer.screenshot(path=args.output / "login.png", full_page=True)
            assert buyer.request.get(args.url + "/api/staff/customers").status == 401
            denied = buyer.request.post(args.url + "/api/ask", data={"message": "查看我的订单"})
            assert denied.ok and denied.json()["state"]["role"] == "guest"
            assert order not in denied.text()
            assert buyer.request.post(args.url + "/api/confirm", data={"draft_id": "missing"}).status == 401
            login(buyer, first)
            expect(buyer.get_by_role("heading", name="买家售后助手")).to_be_visible()
            assert buyer.request.get(args.url + "/api/staff/customers").status == 403
            log = buyer.get_by_role("log", name="买家对话")

            def ask(question, result):
                buyer.get_by_label("发给助手").fill(question)
                buyer.get_by_role("button", name="发送", exact=True).click()
                expect(log.locator(".agent").last).to_contain_text(result)

            ask("查看我的订单", order)
            expect(log).not_to_contain_text(foreign)
            ask(f"查{foreign}的价格", "当前账号没有可查询")
            ask(f"查{order}的价格", "演示单价")
            ask("查优惠券", "优惠券")
            ask("查退换货要求", "签收后")
            ask("查物流", "模拟运单")
            ask(f"申请退货 {order}", "已登记")
            with closing(sqlite3.connect(args.db)) as db:
                assert db.execute("SELECT count(*) FROM tickets").fetchone()[0] == 0
            buyer.get_by_role("button", name="退换货", exact=True).click()
            buyer.locator("#return-basis").select_option("quality")
            buyer.locator("#return-description").fill("样例包装破损")
            buyer.get_by_role("button", name="确认提交退换货", exact=True).click()
            expect(buyer.locator("#return-cases")).to_contain_text("待人工核实")
            buyer.get_by_role("button", name="关闭退换货", exact=True).click()
            ask("查售后进度", "待人工核实")
            buyer.reload(wait_until="networkidle")
            expect(log).to_contain_text("已登记申请 #1")
            buyer.screenshot(path=args.output / "buyer.png", full_page=True)

            staff = browser.new_page(viewport={"width": 1320, "height": 980})
            staff.goto(args.url + "/?panel=staff", wait_until="networkidle")
            login(staff, {"id": accounts["staff"]["id"], "password": "incorrect-password"}, staff=True)
            expect(staff.get_by_role("alert").first).to_contain_text("账号、密码或登录身份有误")
            login(staff, accounts["staff"], staff=True)
            expect(staff.get_by_role("heading", name="企业售后工作台")).to_be_visible()
            expect(staff.get_by_text(first["id"], exact=False).filter(has_text="演示买家").first).to_be_visible()
            expect(staff.locator("#profile")).to_contain_text("虚构地址")
            expect(staff.locator("#staff-orders")).to_contain_text(order)
            staff.get_by_role("button", name="退换货申请", exact=True).click()
            expect(staff.locator("#staff-return-list")).to_contain_text("样例包装破损")
            assert staff.request.post(args.url + "/api/ask", data={"message": "查看我的订单"}).status == 403
            staff.screenshot(path=args.output / "staff.png", full_page=True)
            staff.get_by_role("button", name="商品退换货规则").click()
            expect(staff.get_by_role("table", name="商品退换货规则")).to_be_visible()
            expect(staff.locator("#policy-rows tr")).to_have_count(policy_count)
            staff.screenshot(path=args.output / "policies.png", full_page=False)
            staff.get_by_role("button", name="退出登录").click()
            expect(staff.get_by_role("heading", name="登录企业售后")).to_be_visible()
            assert staff.request.get(args.url + "/api/staff/customers").status == 401

            mobile = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
            mobile.goto(args.url, wait_until="networkidle")
            expect(mobile.get_by_role("heading", name="买家售后助手")).to_be_visible()
            assert mobile.evaluate("document.documentElement.scrollWidth") == 390
            mobile.screenshot(path=args.output / "mobile.png", full_page=True)
        finally:
            browser.close()

    with closing(sqlite3.connect(args.db)) as db:
        assert db.execute("SELECT order_id,status FROM return_cases").fetchall() == [(order, "manual")]
        assert db.execute("SELECT count(*) FROM tickets").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM ledger").fetchone()[0] == 0
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    print("匿名、密码和角色检查通过。本人查价、优惠券、退换规则、物流、建单与刷新回查通过。")
    print(f"企业售后可查订单、买家资料、退换货和 {policy_count} 条规则。测试库 1 张待核实申请、零退款。")


if __name__ == "__main__":
    main()
