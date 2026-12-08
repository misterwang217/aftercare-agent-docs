"""Check P3 comparison and two separate read-only merchant instances in Edge."""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from web_acceptance import operator


def run(customer, merchant_a, merchant_b, args):
    def send(message):
        customer.get_by_role("textbox", name="客户消息").fill(message)
        customer.get_by_role("button", name="发送", exact=True).click()
        expect(customer.get_by_role("button", name="发送", exact=True)).to_be_enabled()

    def refresh(page):
        button = page.get_by_role("button", name="刷新简报")
        button.click()
        expect(button).to_be_enabled()

    def finance(action, ticket):
        result = operator(args.db, action, str(ticket))
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    def confirm(ticket):
        customer.get_by_role("button", name="确认提交", exact=True).click()
        expect(customer.locator('[data-tool="confirm"]').first).to_contain_text(f"工单 #{ticket}")

    def snapshot():
        with closing(sqlite3.connect(args.db)) as db:
            return {
                "orders": db.execute("SELECT o.id,o.customer,m.shop_id,o.paid FROM orders o JOIN demo_shop_orders m ON o.id=m.order_id ORDER BY o.id").fetchall(),
                "tickets": db.execute("SELECT id,order_id,status FROM tickets ORDER BY id").fetchall(),
                "ledger": db.execute("SELECT ticket,amount FROM ledger ORDER BY ticket").fetchall(),
            }

    customer.goto(args.url, wait_until="networkidle")
    customer.get_by_text("商品比较", exact=True).click()
    first, second = customer.get_by_label("第一款商品"), customer.get_by_label("第二款商品")
    compare = customer.get_by_role("button", name="对比所选商品")
    first.select_option("P501")
    second.select_option("P501")
    expect(compare).to_be_disabled()
    second.select_option("P502")
    compare.click()
    table = customer.get_by_role("table", name="已查询的商品规格和政策")
    expect(table).to_contain_text("16 升")
    expect(table).to_contain_text("22 升")
    expect(table.get_by_role("row", name="重量").get_by_role("cell").last).to_have_text("待核实")
    expect(table.get_by_role("row", name="退货政策").get_by_role("cell").last).to_have_text("待核实")
    expect(table).to_contain_text("虚构店铺规则 QH-R1")
    expect(customer.locator('[data-tool="compare_products"]').first).to_contain_text("P501 v1")
    send("比较青禾通勤包和远山轻行包")
    expect(customer.get_by_role("log")).to_contain_text("已对比青禾通勤包和远山轻行包")
    expect(customer.locator('[data-tool="list_products"]').first).to_contain_text("P501")
    customer.reload(wait_until="networkidle")
    customer.get_by_text("商品比较", exact=True).click()
    expect(table).to_contain_text("虚构商品规格表 P502 v1")
    expect(table).to_contain_text("239.00 元")
    customer.screenshot(path=args.output / "01-comparison.png", full_page=True)
    assert snapshot()["tickets"] == snapshot()["ledger"] == []
    assert customer.request.get(f"{args.url}/api/merchant").status == 404

    merchant_a.goto(args.merchant_a, wait_until="networkidle")
    merchant_b.goto(args.merchant_b, wait_until="networkidle")
    expect(merchant_a.get_by_role("heading", name="青禾演示店")).to_be_visible()
    expect(merchant_b.get_by_role("heading", name="远山演示店")).to_be_visible()
    expect(merchant_a.locator("#merchant-paid")).to_contain_text("279.00")
    expect(merchant_b.locator("#merchant-paid")).to_contain_text("239.00")
    for page, url in ((merchant_a, args.merchant_a), (merchant_b, args.merchant_b)):
        assert page.request.get(f"{url}/api/state").status == 404
        assert page.request.get(f"{url}/api/merchant?shop_id=shop-a").status == 404
        assert page.request.post(f"{url}/api/session", data={"customer": "demo"}).status == 405
        assert page.request.post(f"{url}/api/action", data={"action": "confirm"}).status == 405
        expect(page.locator("#merchant-refunds")).to_have_text("0")

    send("我要为 T501 申请退款，原因是演示退货")
    confirm(1)
    finance("approve", 1)
    refresh(merchant_a)
    expect(merchant_a.locator("#merchant-refunds")).to_have_text("0")
    finance("refund", 1)
    send("我要为 T503 申请退款，原因是演示退货")
    confirm(2)
    finance("approve", 2)
    finance("refund", 2)

    customer.get_by_label("会话身份").select_option("other")
    expect(customer.get_by_role("button", name="选择订单 青禾双肩小包 T502")).to_be_visible()
    expect(table).to_have_count(0)
    send("T502 想退一件")
    expect(customer.locator("#draft-amount")).to_have_text("75.00 元")
    confirm(3)
    finance("approve", 3)
    assert finance("refund", 3) == finance("refund", 3)
    refresh(merchant_a)
    refresh(merchant_b)
    expect(merchant_a.locator("#merchant-paid")).to_contain_text("279.00")
    expect(merchant_a.locator("#merchant-refunded")).to_contain_text("204.00")
    expect(merchant_a.locator("#merchant-orders")).to_have_text("2")
    expect(merchant_a.locator("#merchant-refunds")).to_have_text("2")
    expect(merchant_b.locator("#merchant-refunded")).to_contain_text("239.00")
    expect(merchant_b.locator("#merchant-refunds")).to_have_text("1")
    merchant_a.screenshot(path=args.output / "02-shop-a.png", full_page=True)
    merchant_b.set_viewport_size({"width": 390, "height": 844})
    merchant_b.screenshot(path=args.output / "03-shop-b-mobile.png", full_page=True)
    assert merchant_b.locator("body").evaluate("body => body.scrollWidth <= innerWidth")
    result = snapshot()
    assert result["orders"] == [("T501", "demo", "shop-a", "129.00"), ("T502", "other", "shop-a", "150.00"),
                                ("T503", "demo", "shop-b", "239.00")]
    assert result["tickets"] == [(1, "T501", "模拟退款已登记"), (2, "T503", "模拟退款已登记"),
                                 (3, "T502", "模拟退款已登记")]
    assert result["ledger"] == [(1, "129.00"), (2, "239.00"), (3, "75.00")]
    for key, page, url in (("shop-a", merchant_a, args.merchant_a), ("shop-b", merchant_b, args.merchant_b)):
        result[key] = page.request.get(f"{url}/api/merchant").json()
        assert set(result[key]) == {"shop", "currency", "order_count", "paid_cents", "refund_count", "refunded_cents"}
    (args.output / "terminal.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("--url", "--merchant-a", "--merchant-b"):
        parser.add_argument(flag, required=True)
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", headless=True)
        pages = [browser.new_page(viewport={"width": 1440, "height": 1000}) for _ in range(3)]
        errors = []
        for page in pages:
            page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            run(*pages, args)
            assert not errors, errors
        except Exception:
            for index, page in enumerate(pages):
                page.screenshot(path=args.output / f"failure-{index}.png", full_page=True)
            raise
        finally:
            (args.output / "browser.log").write_text("\n".join(errors) or "无页面脚本错误\n", encoding="utf-8")
            browser.close()
    print("P3 商品比较、客户隔离及两店只读简报通过。")


if __name__ == "__main__":
    main()
