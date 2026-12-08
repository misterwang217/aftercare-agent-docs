"""Replay P1 on an isolated synthetic database started with --partial-demo."""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from web_acceptance import operator


def run(page, url, database, output):
    def state():
        return page.request.get(f"{url}/api/state").json()["state"]

    def send(text):
        field = page.get_by_role("textbox", name="客户消息")
        field.fill(text)
        page.get_by_role("button", name="发送", exact=True).click()
        expect(page.get_by_role("button", name="发送", exact=True)).to_be_enabled()

    def action(name, **values):
        return page.request.post(f"{url}/api/action", data={"session": state()["session"], "action": name, **values})

    def conditions():
        with closing(sqlite3.connect(database)) as db:
            return (
                db.execute("SELECT id,order_id,status,quantity,amount_cents FROM tickets ORDER BY id").fetchall(),
                db.execute("SELECT ticket,amount FROM ledger ORDER BY ticket").fetchall(),
            )

    page.goto(url, wait_until="networkidle")
    send("上个月买了两件背包，想退一件")
    expect(page.get_by_role("log")).to_contain_text("多笔候选")
    expect(page.locator('[data-tool="search_orders"]')).to_contain_text("T301")
    expect(page.locator('[data-tool="search_orders"]')).to_contain_text("T302")
    assert conditions() == ([], [])
    page.get_by_role("button", name="选择订单 青禾双肩包·蓝色 T301").click()
    expect(page.get_by_role("button", name="选择订单 青禾双肩包·蓝色 T301")).to_have_attribute("aria-pressed", "true")
    send("想退一件")
    amount = page.locator("#draft-amount")
    expect(amount).to_have_text("75.00 元")
    old_id = state()["draft"]["id"]
    page.screenshot(path=output / "01-partial-quote.png", full_page=True)

    field = page.get_by_label("退货件数")
    field.fill("2")
    expect(page.get_by_role("button", name="确认提交")).to_be_disabled()
    page.get_by_role("button", name="重新核算").click()
    expect(amount).to_have_text("150.00 元")
    assert action("confirm", draft_id=old_id).status == 409
    assert conditions() == ([], [])
    field.fill("1")
    page.get_by_role("button", name="重新核算").click()
    expect(amount).to_have_text("75.00 元")

    event_log = []
    for ticket_id in (1, 2):
        if ticket_id == 2:
            send("想退剩下的一件")
            expect(amount).to_have_text("75.00 元")
        active_id = state()["draft"]["id"]
        page.get_by_role("button", name="确认提交").click()
        expect(page.locator('[data-tool="confirm"]').first).to_contain_text(f"工单 #{ticket_id}")
        replay = action("confirm", draft_id=active_id)
        assert replay.ok and replay.json()["receipt"]["id"] == ticket_id
        assert len(conditions()[0]) == ticket_id and len(conditions()[1]) == ticket_id - 1
        assert operator(database, "refund", str(ticket_id)).returncode
        assert operator(database, "approve", str(ticket_id)).returncode == 0
        refund = operator(database, "refund", str(ticket_id))
        repeated = operator(database, "refund", str(ticket_id))
        assert refund.returncode == repeated.returncode == 0
        assert json.loads(refund.stdout) == json.loads(repeated.stdout)
        event_log.append(json.loads(refund.stdout))
        assert len(conditions()[1]) == ticket_id

    page.reload(wait_until="networkidle")
    page.get_by_role("button", name="查询工单进度", exact=True).click()
    expect(page.locator("#return-applications")).to_contain_text("申请 #1")
    expect(page.locator("#return-applications")).to_contain_text("申请 #2")
    page.screenshot(path=output / "02-two-applications.png", full_page=True)
    send("想退一件")
    expect(page.get_by_role("log")).to_contain_text("剩余可退数量")
    page.get_by_label("会话身份").select_option("other")
    expect(page.get_by_role("button", name="选择订单 文具 T201")).to_be_visible()
    assert action("progress", order_id="T301").status == 409
    assert action("select", order_id="T301").status == 409
    assert action("withdraw", ticket_id=1).status == 409
    tickets, ledger = conditions()
    assert tickets == [(1, "T301", "模拟退款已登记", 1, 7500), (2, "T301", "模拟退款已登记", 1, 7500)]
    assert ledger == [(1, "75.00"), (2, "75.00")]
    (output / "terminal.json").write_text(json.dumps({"tickets": tickets, "ledger": ledger, "finance": event_log},
                                                      ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        try:
            run(page, args.url.rstrip("/"), args.db, args.output)
        except Exception:
            page.screenshot(path=args.output / "failure.png", full_page=True)
            raise
        finally:
            browser.close()
    print("P1 浏览器闭环通过。已退 2 件、共 150.00 元，旧确认和跨客户访问均被拒绝。")


if __name__ == "__main__":
    main()
