"""Verify buyer order selection and a multi-turn return on the local portal."""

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
        order, owner, title = db.execute("""
            SELECT o.id,o.customer,o.title FROM orders o JOIN portal_orders d ON o.id=d.order_id
            JOIN portal_product_specs s ON s.product_id=d.product_id
            WHERE o.status='已签收' AND EXISTS (
                SELECT 1 FROM orders other WHERE other.customer=o.customer AND other.title=o.title AND other.id<>o.id
            ) ORDER BY o.customer,o.id LIMIT 1
        """).fetchone()
        candidates = [row[0] for row in db.execute("SELECT id FROM orders WHERE customer=? AND title=?", (owner, title))]
        tickets_before = db.execute("SELECT count(*) FROM tickets").fetchone()[0]
        ledger_before = db.execute("SELECT count(*) FROM ledger").fetchone()[0]
    account = next(item for item in credentials["buyers"] if item["id"] == owner)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", headless=True)
        try:
            buyer = browser.new_page(viewport={"width": 1320, "height": 980})
            buyer.goto(args.url, wait_until="networkidle")
            login(buyer, account)
            latest = buyer.get_by_role("log", name="买家对话").locator(".agent").last
            options = buyer.locator("#order-options").get_by_role("button")

            def ask(question):
                buyer.get_by_label("发给助手").fill(question)
                buyer.get_by_role("button", name="发送", exact=True).click()

            ask(f"查 {title} 的参数、运费、预计到货和优惠券")
            expect(latest).to_contain_text("找到多笔本人订单")
            expect(options).to_have_count(len(candidates))
            for candidate in candidates:
                expect(options.filter(has_text=candidate)).to_be_visible()
            buyer.screenshot(path=args.output / "order-options.png", full_page=True)

            buyer.reload(wait_until="networkidle")
            options.filter(has_text=order).click()
            for expected in (order, "模拟规格", "出库后预计", "优惠券"):
                expect(latest).to_contain_text(expected)
            expect(options).to_have_count(0)
            buyer.screenshot(path=args.output / "combined-answer.png", full_page=True)

            ask("申请退货一件")
            expect(latest).to_contain_text("已登记")
            buyer.get_by_role("button", name="退换货", exact=True).click()
            expect(buyer.locator("#return-order")).to_have_value(order)
            with closing(sqlite3.connect(args.db)) as db:
                assert db.execute("SELECT count(*) FROM tickets").fetchone()[0] == tickets_before
                assert db.execute("SELECT count(*) FROM ledger").fetchone()[0] == ledger_before
            buyer.screenshot(path=args.output / "return-draft.png", full_page=True)
            buyer.get_by_role("button", name="关闭退换货", exact=True).click()
            expect(buyer.locator("#draft")).to_be_hidden()
        finally:
            browser.close()

    with closing(sqlite3.connect(args.db)) as db:
        assert db.execute("SELECT count(*) FROM tickets").fetchone()[0] == tickets_before
        assert db.execute("SELECT count(*) FROM ledger").fetchone()[0] == ledger_before
    print("Edge 通过：按商品名匹配本人多单、刷新后选单并续答、打开和关闭申请。工单及账本均无新增。")


if __name__ == "__main__":
    main()
