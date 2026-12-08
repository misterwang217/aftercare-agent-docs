"""Exercise authenticated returns and exchanges through the browser and operator CLI."""

import argparse
from base64 import b64decode
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from contextlib import closing

from playwright.sync_api import expect, sync_playwright
from web_commerce import login


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--accounts", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    credentials = json.loads(args.accounts.read_text(encoding="utf-8"))
    reports = []

    def totals():
        with closing(sqlite3.connect(args.db)) as db:
            integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
            assert integrity == "ok" and not db.execute("PRAGMA foreign_key_check").fetchall()
            return {table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                    for table in ("orders", "return_cases", "tickets", "refund_approvals", "ledger")}

    def operator(script, *arguments, ok=True):
        result = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "src" / script), "--db",
                                 str(args.db.resolve()), *map(str, arguments)], capture_output=True, text=True,
                                encoding="utf-8", cwd=ROOT)
        assert (result.returncode == 0) == ok, result.stderr
        if ok:
            return json.loads(result.stdout)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1050})
        staff = browser.new_page(viewport={"width": 1440, "height": 1050})

        def say(text, reply):
            page.get_by_label("发给助手", exact=True).fill(text)
            page.get_by_role("button", name="发送", exact=True).click()
            expect(page.locator("#buyer-messages .agent").last).to_contain_text(reply)

        def reopen():
            dialog = page.locator("#return-desk")
            if dialog.is_visible():
                dialog.get_by_role("button", name="关闭退换货", exact=True).click()
            page.get_by_role("button", name="退换货", exact=True).click()

        def submit(order, *, kind="return", quality=False, target=""):
            reopen()
            dialog = page.locator("#return-desk")
            order_field = dialog.get_by_label("订单号", exact=True)
            order_field.fill(order)
            order_field.press("Tab")
            line = dialog.locator("#return-line")
            expect(line).to_have_value("CUP-S")
            if kind == "exchange":
                dialog.locator("#return-kind").select_option(kind)
                dialog.get_by_label("目标商品规格编号", exact=True).fill(target)
            if quality:
                dialog.locator("#return-basis").select_option("quality")
                dialog.get_by_label("问题描述", exact=True).fill("使用十分钟后漏水，暂时拍不到。")
            else:
                dialog.get_by_role("checkbox", name="商品保持完好，配件及赠品可一并寄回").check()
            with page.expect_response(lambda response: response.url.endswith("/api/returns") and response.request.method == "POST") as pending:
                dialog.get_by_role("button", name="确认提交退换货", exact=True).click()
            result = pending.value
            assert result.ok, result.text()
            return result.json()["case"]

        def staff_approve(claim):
            staff.get_by_role("button", name="退换货申请", exact=True).click()
            card = staff.locator(".return-case").filter(has=staff.get_by_text(claim["order_id"], exact=True))
            card.get_by_role("button", name="确认寄回信息", exact=True).click()
            expect(card).to_contain_text("待买家寄回")

        def ship(claim, waybill):
            reopen()
            card = page.locator("#return-cases .return-case").filter(has=page.get_by_text(claim["order_id"], exact=True))
            card.get_by_label("退回运单号", exact=True).fill(waybill)
            with page.expect_response(lambda response: response.url.endswith("/api/returns") and response.request.method == "POST"):
                card.get_by_role("button", name="登记运单", exact=True).click()
            expect(card).to_contain_text("退回件在途", timeout=15000)

        try:
            page.goto(args.url, wait_until="networkidle")
            say("退换货政策", "第 8 至 14 天")
            assert page.request.get(args.url + "/api/returns?order=ORD-9807").status == 401
            say("我要直接退货 ORD-9807", "请先登录")
            say("BUY-001", "请先登录")
            expect(page.locator("#current-id")).to_have_text("")
            page.get_by_label("买家密码", exact=True).fill("invalid-demo-password")
            page.get_by_role("button", name="登录买家账号", exact=True).click()
            expect(page.locator("#buyer-login-error")).to_have_text("账号、密码或登录身份有误。")
            login(page, credentials["buyers"][0])
            expect(page.locator("#buyer-messages .agent").last).to_contain_text("已登记申请时间")
            other = page.request.get(args.url + "/api/returns?order=ORD-9820")
            absent = page.request.get(args.url + "/api/returns?order=ORD-999999")
            assert other.status == absent.status == 400 and other.json() == absent.json()
            initial = totals()
            assert initial["return_cases"] == initial["tickets"] == initial["ledger"] == 0

            # Move the clock to day 8 only after the buyer's day-7 declaration was authenticated.
            subprocess.run([sys.executable, str(ROOT / "src" / "shopping_goal_demo.py"), "--db", str(args.db.resolve()),
                            "clock", "2026-12-08T10:00:00+08:00"], cwd=ROOT, check=True)
            claim = submit("ORD-9807")
            assert claim["status"] == "review" and claim["notified_at"].startswith("2026-12-07")
            page.screenshot(path=args.output / "buyer-application.png")
            staff.goto(args.url + "/?panel=staff", wait_until="networkidle")
            login(staff, credentials["staff"], staff=True)
            staff_approve(claim)
            ship(claim, "MOCK-RETURN-9807")
            assert page.request.post(args.url + "/api/returns", data={"action": "received", "id": claim["id"],
                                                                     "event_key": "buyer-illegal"}).status == 400
            assert totals()["ledger"] == 0
            for action in ("received", "accept", "accept"):
                claim = operator("return_demo.py", "event", "warehouse", claim["id"], f"case1:{action}", action)
            assert claim["status"] == "refund" and totals()["tickets"] == 1
            ticket = claim["ticket_id"]
            operator("aftercare.py", "finance", "refund", ticket, ok=False)
            assert totals()["ledger"] == 0
            operator("aftercare.py", "finance", "approve", ticket)
            operator("aftercare.py", "finance", "refund", ticket)
            operator("aftercare.py", "finance", "refund", ticket)
            reopen()
            expect(page.locator("#return-cases")).to_contain_text("模拟退款已登记")
            page.screenshot(path=args.output / "buyer-refunded.png")
            reports.append({"flow": "return", "case": claim["id"], "snapshot": totals()})

            exchange = submit("ORD-9819", kind="exchange", quality=True, target="CUP-M")
            card = page.locator("#return-cases .return-case").filter(has=page.get_by_text("ORD-9819", exact=True))
            png = b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/lSkAAAAASUVORK5CYII=")
            for _ in range(2):
                card.locator("input[type=file]").set_input_files({"name": "示例凭证.png", "mimeType": "image/png", "buffer": png})
                card.get_by_role("button", name="上传凭证", exact=True).click()
                expect(card.get_by_role("link", name="示例凭证.png")).to_have_count(1)
            asset = card.get_by_role("link", name="示例凭证.png").get_attribute("href")
            delivered = page.request.get(args.url + asset)
            assert delivered.ok and delivered.body() == png
            other_page = browser.new_page()
            other_page.goto(args.url, wait_until="networkidle")
            login(other_page, credentials["buyers"][1])
            assert other_page.request.get(args.url + asset).status == 400
            other_page.close()
            staff_approve(exchange)
            ship(exchange, "MOCK-RETURN-9819")
            for action in ("received", "accept", "resend"):
                value = ["--value", "MOCK-EXCHANGE-9819"] if action == "resend" else []
                exchange = operator("return_demo.py", "event", "warehouse", exchange["id"], f"case2:{action}",
                                    action, *value)
            reopen()
            expect(page.locator("#return-cases")).to_contain_text("MOCK-EXCHANGE-9819")
            with page.expect_response(lambda response: response.url.endswith("/api/returns") and response.request.method == "POST",
                                      timeout=30000) as confirmed:
                page.get_by_role("button", name="确认收到补寄", exact=True).click()
            assert confirmed.value.ok and confirmed.value.json()["case"]["status"] == "closed"
            expect(page.locator("#return-cases")).to_contain_text("换货已完成", timeout=15000)
            final = totals()
            assert final == {**initial, "return_cases": 2, "tickets": 1, "refund_approvals": 1, "ledger": 1}
            reports.append({"flow": "exchange", "case": exchange["id"], "snapshot": final})
            page.screenshot(path=args.output / "buyer-exchanged.png")
            (args.output / "summary.json").write_text(json.dumps(reports, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            page.screenshot(path=args.output / "failure.png")
            raise
        finally:
            browser.close()
    print("退换货浏览器验收通过。")


if __name__ == "__main__":
    main()
