"""Check simulated catalogue attributes through both authenticated panels."""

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
    accounts = json.loads(args.accounts.read_text(encoding="utf-8"))
    buyers = {item["id"]: item for item in accounts["buyers"]}
    with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        product_count = db.execute("SELECT count(*) FROM portal_product_specs").fetchone()[0]
        samples = {}
        for kind in ("手机", "香薰机"):
            samples[kind] = db.execute("""
                SELECT o.id,o.customer,p.product_id FROM orders o JOIN portal_orders p ON p.order_id=o.id
                JOIN portal_product_specs s USING(product_id) WHERE s.kind=? ORDER BY o.id LIMIT 1
            """, (kind,)).fetchone()

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", headless=True)
        try:
            for index, (kind, expected) in enumerate((("手机", ("芯片制程", "机身尺寸")),
                                                     ("香薰机", ("模拟香型", "水箱容积"))), 1):
                order, owner, sku = samples[kind]
                buyer = browser.new_page(viewport={"width": 1320, "height": 980})
                buyer.goto(args.url, wait_until="networkidle")
                login(buyer, buyers[owner])
                buyer.get_by_label("发给助手").fill(f"查 {order} 的商品参数")
                buyer.get_by_role("button", name="发送", exact=True).click()
                log = buyer.get_by_role("log", name="买家对话")
                expect(log).to_contain_text("模拟规格")
                for field in (*expected, sku):
                    expect(log).to_contain_text(field)
                assert buyer.request.get(args.url + "/api/staff/products").status == 403
                buyer.screenshot(path=args.output / f"buyer-specs-{index}.png", full_page=True)
            staff = browser.new_page(viewport={"width": 1320, "height": 980})
            staff.goto(args.url, wait_until="networkidle")
            login(staff, accounts["staff"], staff=True)
            staff.get_by_role("button", name="模拟商品规格").click()
            expect(staff.locator("#product-rows tr")).to_have_count(product_count)
            expect(staff.locator("#product-rows")).to_contain_text("水箱容积")
            expect(staff.locator("#product-rows")).to_contain_text("芯片制程")
            staff.screenshot(path=args.output / "staff-catalogue.png", full_page=True)
        finally:
            browser.close()
    print(f"Edge 通过：买家查询手机与香薰机订单规格、企业售后权限及 {product_count} 个商品规格。")


if __name__ == "__main__":
    main()
