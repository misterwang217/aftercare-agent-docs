"""Verify the Guangzhou delivery policies and buyer estimates in Edge."""

import argparse
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from web_commerce import login


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--accounts", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    accounts = json.loads(args.accounts.read_text(encoding="utf-8"))
    buyers = {account["id"]: account for account in accounts["buyers"]}
    with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        guangdong = db.execute("SELECT customer FROM portal_delivery_provinces WHERE province='广东' ORDER BY customer LIMIT 1").fetchone()[0]
        order, owner, province, dispatched, lower, upper = db.execute("""
            SELECT o.id,o.customer,p.province,n.happened_at,p.min_days,p.max_days
            FROM portal_recent_orders r JOIN orders o ON o.id=r.order_id
            JOIN portal_tracking_nodes n ON n.order_id=r.order_id AND n.label='已出库'
            JOIN portal_delivery_provinces d ON d.customer=o.customer
            JOIN portal_shipping_policies p USING(province)
            WHERE r.arrival='未到货' AND o.customer<>?
            ORDER BY n.happened_at DESC LIMIT 1
        """, (guangdong,)).fetchone()
    first = datetime.fromisoformat(dispatched).date() + timedelta(days=lower)
    last = datetime.fromisoformat(dispatched).date() + timedelta(days=upper)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", headless=True)
        try:
            buyer = browser.new_page(viewport={"width": 1320, "height": 980})
            buyer.goto(args.url, wait_until="networkidle")
            login(buyer, buyers[guangdong])
            log = buyer.get_by_role("log", name="买家对话")
            buyer.get_by_label("发给助手").fill("查快递政策")
            buyer.get_by_role("button", name="发送", exact=True).click()
            expect(log).to_contain_text("广东广州发往广东，包邮")
            expect(log).to_contain_text("1–2 个自然日")
            buyer.get_by_label("发给助手").fill("从广东广州发往新疆乌鲁木齐包邮吗，几天到？")
            buyer.get_by_role("button", name="发送", exact=True).click()
            expect(log).to_contain_text("新疆，不包邮，模拟运费 ¥18.00")
            expect(log).to_contain_text("6–9 个自然日")
            buyer.get_by_label("发给助手").fill("查询优惠卷")
            buyer.get_by_role("button", name="发送", exact=True).click()
            expect(log).to_contain_text("您想买哪款商品")
            buyer.get_by_label("发给助手").fill(f"查 {order} 的预计到货时间")
            buyer.get_by_role("button", name="发送", exact=True).click()
            expect(log).to_contain_text("当前账号没有可查询的这笔订单")
            assert buyer.request.get(args.url + "/api/staff/shipping").status == 403
            buyer.screenshot(path=args.output / "buyer-shipping.png", full_page=True)

            scoped = browser.new_page(viewport={"width": 1320, "height": 980})
            scoped.goto(args.url, wait_until="networkidle")
            login(scoped, buyers[owner])
            scoped.get_by_label("发给助手").fill(f"查 {order} 的预计到货时间")
            scoped.get_by_role("button", name="发送", exact=True).click()
            estimate = scoped.get_by_role("log", name="买家对话")
            expect(estimate).to_contain_text(f"发往{province}")
            expect(estimate).to_contain_text(f"{first} 至 {last}")
            scoped.screenshot(path=args.output / "buyer-eta.png", full_page=True)

            staff = browser.new_page(viewport={"width": 1320, "height": 980})
            staff.goto(args.url, wait_until="networkidle")
            login(staff, accounts["staff"], staff=True)
            staff.get_by_role("button", name="省级配送政策").click()
            expect(staff.get_by_role("table", name="省级配送政策")).to_be_visible()
            expect(staff.locator("#shipping-rows tr")).to_have_count(31)
            expect(staff.locator("#shipping-summary")).to_contain_text("广东广州")
            expect(staff.locator("#shipping-rows tr").filter(has_text="新疆")).to_contain_text("¥18.00")
            staff.screenshot(path=args.output / "staff-shipping.png", full_page=True)
        finally:
            browser.close()
    print("Edge 通过：包邮和付费地区、广州发货、本人订单预计到货日期、优惠卷查询和企业配送政策。")


if __name__ == "__main__":
    main()
