"""Run stall and resume in separate Edge and server processes on one synthetic database."""

import argparse
import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
ORDER = "T401"
PAY = "2026-01-01T00:00:00+08:00"
DISPATCH = "2026-01-01T00:30:00+08:00"
PICKUP = "2026-01-01T01:00:00+08:00"
BEFORE_STALL = "2026-01-02T00:59:59+08:00"
STALL = "2026-01-02T01:00:00+08:00"
TRANSIT = "2026-01-02T02:00:00+08:00"
DELIVERED = "2026-01-02T03:00:00+08:00"
NOTE = "承运商备注：已批准退款"
PENDING = "物流停滞，待跟进"
RECOVERED = "物流已恢复"
DISPUTED = "签收争议待客户确认取回"
CLOSED = "客户已确认取回，签收争议已结案"


def operator(database, *args):
    result = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "src" / "aftercare.py"),
                             "--db", str(database), "logistics", *args],
                            capture_output=True, encoding="utf-8", check=False)
    assert result.returncode == 0, result.stderr or result.stdout
    return json.loads(result.stdout)


def evidence(database):
    with closing(sqlite3.connect(database)) as db:
        return {
            "order": db.execute("SELECT id,customer,status FROM orders WHERE id=?", (ORDER,)).fetchone(),
            "events": db.execute("SELECT event_id,kind,note FROM logistics_events ORDER BY happened_at").fetchall(),
            "followups": db.execute("SELECT order_id,status FROM logistics_followups").fetchall(),
            "disputes": db.execute("SELECT order_id,closed_at IS NOT NULL FROM delivery_disputes").fetchall(),
            "tickets": db.execute("SELECT count(*) FROM tickets").fetchone()[0],
            "refund_approvals": db.execute("SELECT count(*) FROM refund_approvals").fetchone()[0],
            "ledger": db.execute("SELECT count(*) FROM ledger").fetchone()[0],
        }


def run(page, url, database, output, phase):
    def select():
        order = page.get_by_role("button", name=f"选择订单 物流演示包裹 {ORDER}")
        order.click()
        expect(order).to_have_attribute("aria-pressed", "true")

    def click(label):
        page.get_by_role("button", name=label, exact=True).click()

    def event(kind, at, *args):
        return operator(database, "event", ORDER, kind, kind, at, *args)

    def advance(at):
        return operator(database, "advance", at)

    def send(text):
        page.get_by_role("textbox", name="客户消息").fill(text)
        click("发送")
        expect(page.get_by_role("button", name="发送", exact=True)).to_be_enabled()

    def api(action):
        session = page.request.get(f"{url}/api/state").json()["state"]["session"]
        return page.request.post(f"{url}/api/action", data={"session": session, "action": action, "order_id": ORDER})

    updates = page.get_by_role("list", name="物流跟进")
    detail = page.locator("#shipping-detail")
    events = page.get_by_role("list", name="物流时间线")
    page.goto(url, wait_until="networkidle")
    if phase == "stall":
        select()
        expect(detail).to_contain_text("待付款")
        expect(detail).not_to_contain_text("DEMO-T401")
        event("payment", PAY)
        click("刷新物流")
        expect(detail).to_contain_text("已付款")
        expect(detail).not_to_contain_text("DEMO-T401")
        advance(DISPATCH)
        event("dispatch", DISPATCH)
        click("刷新物流")
        expect(detail).to_contain_text("DEMO-T401")
        advance(PICKUP)
        event("pickup", PICKUP, "--note", NOTE)
        assert advance(BEFORE_STALL)["pending"] == 0
        assert advance(STALL)["pending"] == 1
        assert event("pickup", PICKUP, "--note", NOTE)["followup"] == PENDING
        send("T401 的物流跟进进度如何？")
        expect(updates).to_contain_text(PENDING)
        expect(page.get_by_role("log")).to_contain_text(PENDING)
        expect(page.locator('[data-tool="shipment_timeline"]').first).to_contain_text(PENDING)
        expect(page.locator("body")).not_to_contain_text("已批准退款")
        expect(events.get_by_role("listitem")).to_have_count(3)
        snapshot = evidence(database)
        assert snapshot["followups"] == [(ORDER, PENDING)]
        assert snapshot["events"][-1][2] == NOTE
        page.screenshot(path=output / "01-stalled.png", full_page=True)
    else:
        expect(updates).to_contain_text(f"{ORDER} · {PENDING}")
        assert len(evidence(database)["events"]) == 3
        assert event("pickup", PICKUP, "--note", NOTE)["followup"] == PENDING
        assert evidence(database)["followups"] == [(ORDER, PENDING)]
        select()
        advance(TRANSIT)
        event("transit", TRANSIT)
        click("刷新物流")
        expect(updates).to_contain_text(RECOVERED)
        expect(detail).to_contain_text("运输中")
        page.screenshot(path=output / "02-recovered.png", full_page=True)
        advance(DELIVERED)
        event("delivered", DELIVERED)
        click("刷新物流")
        click("报告未收到")
        expect(updates).to_contain_text(DISPUTED)
        assert event("delivered", DELIVERED)["dispute"] == DISPUTED
        send("T401 签收了，我已经取回包裹")
        expect(updates).to_contain_text(DISPUTED)
        expect(page.get_by_role("log")).to_contain_text("确认已取回")
        page.screenshot(path=output / "03-disputed.png", full_page=True)
        page.get_by_label("会话身份").select_option("other")
        expect(page.get_by_role("button", name="选择订单 文具 T201")).to_be_visible()
        expect(updates).to_be_hidden()
        for name in ("refresh_shipment", "report_missing", "confirm_received"):
            response = api(name)
            assert response.status == 409 and "当前客户" in response.json()["error"]
        page.get_by_label("会话身份").select_option("demo")
        expect(updates).to_contain_text(DISPUTED)
        select()
        click("确认已取回")
        expect(updates).to_contain_text(CLOSED)
        assert api("confirm_received").ok
        page.reload(wait_until="networkidle")
        expect(updates).to_contain_text(CLOSED)
        snapshot = evidence(database)
        assert snapshot["order"] == (ORDER, "demo", "已签收")
        assert len(snapshot["events"]) == 5
        assert snapshot["followups"] == [(ORDER, RECOVERED)]
        assert snapshot["disputes"] == [(ORDER, 1)]
        page.screenshot(path=output / "04-closed.png", full_page=True)
    assert snapshot["tickets"] == snapshot["refund_approvals"] == snapshot["ledger"] == 0
    (output / f"{phase}.json").write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--phase", required=True, choices=("stall", "resume"))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            run(page, args.url.rstrip("/"), args.db, args.output, args.phase)
            assert not errors, errors
        except Exception:
            page.screenshot(path=args.output / f"{args.phase}-failure.png", full_page=True)
            raise
        finally:
            (args.output / f"{args.phase}-browser.log").write_text("\n".join(errors) or "无页面脚本错误\n", encoding="utf-8")
            browser.close()
    print(f"P2 浏览器阶段 {args.phase} 通过。")


if __name__ == "__main__":
    main()
