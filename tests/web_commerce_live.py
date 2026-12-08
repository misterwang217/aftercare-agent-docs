"""Verify and optionally record the DeepSeek buyer and staff round trip in Edge."""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from time import monotonic

from playwright.sync_api import expect, sync_playwright

from web_commerce import login


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--accounts", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--record", action="store_true")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    accounts = json.loads(args.accounts.read_text(encoding="utf-8"))
    owner = next(account for account in accounts["buyers"] if account["id"] == "BUY-001")
    trace = []

    def terminal():
        with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            return {"tickets": db.execute("SELECT t.id,t.order_id,o.customer,t.status,t.reason FROM tickets t "
                                          "JOIN orders o ON o.id=t.order_id ORDER BY t.id").fetchall(),
                    "ledger": db.execute("SELECT count(*) FROM ledger").fetchone()[0]}

    def state(page, event):
        response = page.request.get(args.url + "/api/state")
        assert response.ok
        data = response.json()["state"]
        trace.append({"step": event, "receipts": data["receipts"], "message": data["messages"][-1], "db": terminal()})
        return data

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", headless=True)
        viewport = {"width": 1440, "height": 1000}
        video_options = {"record_video_dir": args.output, "record_video_size": viewport} if args.record else {}
        context = browser.new_context(viewport=viewport, **video_options)
        page = context.new_page()
        start = monotonic()

        def pause(seconds):
            if args.record:
                page.wait_for_timeout(seconds * 1000)

        try:
            page.goto(args.url, wait_until="networkidle")
            page.screenshot(path=args.output / "login.png")
            pause(5)
            login(page, owner)
            expect(page.locator("#buyer-mode")).to_contain_text("DeepSeek")
            last = page.get_by_role("log", name="买家对话").locator(".agent").last

            def say(message, expected):
                page.get_by_label("发给助手").fill(message)
                page.get_by_role("button", name="发送", exact=True).click()
                expect(last).to_contain_text(expected, timeout=110_000)
                return state(page, message)

            before = terminal()
            assert before == {"tickets": [], "ledger": 0}
            choice = say("我买的三只松鼠每日坚果，想看看商品参数、运费、预计到货和优惠券。", "找到多笔本人订单")
            recognition = next(item for item in choice["receipts"] if item["tool"] == "classify_buyer_query")
            assert {"specs", "shipping", "coupon"} <= set(recognition["intents"])
            select = next(item["id"] for item in choice["choices"] if item["status"] == "已签收")
            page.get_by_text("本轮查询和操作回执", exact=True).click()
            expect(page.locator("#receipt-items")).to_contain_text("DeepSeek 已识别查询")
            page.screenshot(path=args.output / "choice.png")
            pause(12)
            page.locator("#order-options").get_by_role("button").filter(has_text=select).click()
            for value in ("模拟规格", "出库后预计", "优惠券"):
                expect(last).to_contain_text(value)
            looked_up = state(page, "选单后回复")
            assert {"tool": "lookup", "order_id": select} in looked_up["receipts"]
            page.screenshot(path=args.output / "lookup.png")
            pause(19)
            say(f"申请退货 {select}", "已登记")
            pause(8)
            page.get_by_role("button", name="退换货", exact=True).click()
            page.locator("#return-basis").select_option("quality")
            page.locator("#return-description").fill("外包装有破损")
            assert terminal() == before
            page.screenshot(path=args.output / "draft.png")
            pause(13)
            page.get_by_role("button", name="确认提交退换货", exact=True).click()
            expect(page.locator("#return-cases")).to_contain_text("待人工核实")
            page.get_by_role("button", name="关闭退换货", exact=True).click()
            expect(last).to_contain_text("已登记申请 #1")
            state(page, "买家确认")
            final = terminal()
            assert final == before
            pause(9)
            page.reload(wait_until="networkidle")
            progress = say("请帮我查一下刚才提交的售后工单进度。", "待人工核实")
            assert {"tool": "return_progress", "order_id": select} in progress["receipts"]
            page.screenshot(path=args.output / "progress.png")
            pause(13)
            page.get_by_role("link", name="企业售后", exact=True).click()
            expect(page.get_by_role("heading", name="登录企业售后")).to_be_visible()
            login(page, accounts["staff"], staff=True)
            expect(page.get_by_role("heading", name="企业售后工作台")).to_be_visible()
            page.get_by_role("button", name="退换货申请", exact=True).click()
            expect(page.locator("#staff-return-list")).to_contain_text("外包装有破损")
            assert page.request.post(args.url + "/api/ask", data={"message": "查看我的订单"}).status == 403
            page.screenshot(path=args.output / "staff.png")
            pause(10)
            page.get_by_role("button", name="省级配送政策").click()
            expect(page.locator("#shipping-rows tr")).to_have_count(31)
            page.screenshot(path=args.output / "staff-shipping.png")
            pause(max(5, 125 - (monotonic() - start)))
            assert terminal() == final
            (args.output / "trace.json").write_text(json.dumps({"events": trace, "terminal": final}, ensure_ascii=False,
                                                               indent=2), encoding="utf-8")
        except Exception:
            page.screenshot(path=args.output / "failed.png")
            (args.output / "failed-trace.json").write_text(json.dumps(trace, ensure_ascii=False, indent=2), encoding="utf-8")
            raise
        finally:
            video = page.video
            context.close()
            if video and (args.output / "trace.json").exists():
                video.save_as(args.output / "commerce-release.webm")
            browser.close()
    print("Edge 真实 DeepSeek 闭环通过。本人选单、选单续答、买家确认、刷新查回和企业售后通过；一张待核实退换货申请，零退款。")


if __name__ == "__main__":
    main()
