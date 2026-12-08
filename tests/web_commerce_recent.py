"""Verify the seven-day orders, promotions and shipment nodes in Edge."""

import argparse
import json
import sqlite3
from contextlib import closing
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
    credentials = json.loads(args.accounts.read_text(encoding="utf-8"))
    with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        order, customer = db.execute("""
            SELECT o.id,o.customer FROM portal_recent_orders r JOIN orders o ON o.id=r.order_id
            JOIN portal_orders p ON p.order_id=o.id JOIN portal_promotions q ON q.product_id=p.product_id
            CROSS JOIN portal_calendar c
            WHERE r.arrival='已到货' AND q.from_date<=c.as_of AND q.through_date>=c.from_date LIMIT 1
        """).fetchone()
        promotion_count = db.execute("SELECT count(*) FROM portal_promotions").fetchone()[0]
        product_count = db.execute("SELECT count(DISTINCT product_id) FROM portal_promotions").fetchone()[0]
    account = next(item for item in credentials["buyers"] if item["id"] == customer)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", headless=True)
        try:
            buyer = browser.new_page(viewport={"width": 1320, "height": 980})
            buyer.goto(args.url, wait_until="networkidle")
            login(buyer, account)
            log = buyer.get_by_role("log", name="买家对话")
            buyer.get_by_label("发给助手").fill("查最近七天的订单")
            buyer.get_by_role("button", name="发送", exact=True).click()
            expect(log).to_contain_text(order)
            buyer.get_by_label("发给助手").fill(f"查 {order} 的优惠价")
            buyer.get_by_role("button", name="发送", exact=True).click()
            expect(log).to_contain_text("参考价")
            buyer.get_by_role("button", name="查快递", exact=True).click()
            expect(log).to_contain_text("目的地配送网点")
            expect(log).to_contain_text("已签收")
            assert buyer.request.get(args.url + "/api/staff/recent").status == 403
            buyer.screenshot(path=args.output / "buyer.png", full_page=True)

            staff = browser.new_page(viewport={"width": 1320, "height": 980})
            staff.goto(args.url, wait_until="networkidle")
            login(staff, credentials["staff"], staff=True)
            staff.get_by_role("button", name="最近七天订单").click()
            expect(staff.locator("#recent-rows tr")).to_have_count(70)
            expect(staff.locator("#recent-summary")).to_contain_text("已到货 40 笔，未到货 30 笔")
            staff.screenshot(path=args.output / "recent-orders.png", full_page=True)
            staff.get_by_role("button", name="分时优惠价").click()
            expect(staff.locator("#promotion-rows tr")).to_have_count(10)
            staff.screenshot(path=args.output / "promotions.png", full_page=True)
            staff.get_by_label("时段").select_option("all")
            expect(staff.locator("#promotion-rows tr")).to_have_count(promotion_count)
            expect(staff.locator("#promotion-summary")).to_contain_text(f"{product_count} 个商品")
        finally:
            browser.close()
    print("Edge 通过：本人最近订单、优惠价、完整跟踪、企业隔离、70 笔订单及全部优惠时段切换。")


if __name__ == "__main__":
    main()
