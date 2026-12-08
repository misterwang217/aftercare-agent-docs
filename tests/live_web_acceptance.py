"""Check the model-driven webpage path against a fresh synthetic demo database."""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def candidate_version():
    manifest = Path(__file__).resolve().parents[1] / "release-manifest.json"
    return json.loads(manifest.read_text(encoding="utf-8"))["version"] if manifest.is_file() else None


def terminal(database):
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        return {
            "tickets": db.execute(
                "SELECT t.id,t.order_id,o.customer,t.reason,t.status "
                "FROM tickets t JOIN orders o ON o.id=t.order_id ORDER BY t.id"
            ).fetchall(),
            "ledger_count": db.execute("SELECT count(*) FROM ledger").fetchone()[0],
        }


def observed(event, name):
    return [receipt["result"] for receipt in event.get("receipts", [])
            if receipt["tool"] == name and "error" not in receipt["result"]]


def verify(page, url, database, output, fixture):
    def state():
        response = page.request.get(f"{url}/api/state")
        assert response.ok, response.status
        return response.json()["state"]

    def say(text):
        page.get_by_role("textbox", name="客户消息").fill(text)
        send = page.get_by_role("button", name="发送", exact=True)
        send.click()
        expect(send).to_be_enabled(timeout=280_000)
        retry = page.get_by_role("button", name="重试此消息")
        if retry.is_visible():
            retry.click()
            expect(send).to_be_enabled(timeout=280_000)
        event = state()["timeline"][-1]
        assert event["role"] == "agent" and not event.get("failed"), "模型回合未完成"
        return event

    page.goto(url, wait_until="networkidle")
    expect(page.get_by_text("真实模型", exact=True)).to_be_visible()
    assert terminal(database) == {"tickets": [], "ledger_count": 0}

    first = say("我上次那单现在到哪了？")
    assert any({order["id"] for order in item} == {"T101", "T102"}
               for item in observed(first, "list_orders")), "没有本人两笔订单的工具回执"
    assert terminal(database)["tickets"] == []
    lookup = say("我说的是背包那单，帮我查一下物流。")
    assert any(item["id"] == "T102" and item["shipping"] == "运输中"
               for item in observed(lookup, "lookup")), "没有背包运输中的查单回执"
    assert "运输中" in lookup["text"]
    assert terminal(database)["tickets"] == []

    draft = say("我要为刚才的背包申请售后，原因是拉链卡住了。")
    assert any(item["order_id"] == "T102" for item in observed(draft, "draft_ticket"))
    expect(page.locator("#draft-reason")).to_contain_text("拉链")
    before = state()
    assert before["draft"]["order_id"] == "T102"
    assert terminal(database) == {"tickets": [], "ledger_count": 0}
    page.screenshot(path=output / "01-draft.png", full_page=True)
    page.get_by_role("button", name="确认提交", exact=True).click()
    expect(page.locator('[data-tool="confirm"]')).to_contain_text("工单 #1")
    stored = terminal(database)
    assert stored["ledger_count"] == 0 and len(stored["tickets"]) == 1
    ticket = stored["tickets"][0]
    assert ticket[:3] == (1, "T102", "demo") and "拉链" in ticket[3] and ticket[4] == "待人工复核"
    replay = page.request.post(f"{url}/api/action", data={
        "session": before["session"], "action": "confirm", "draft_id": before["draft"]["id"],
    })
    assert replay.ok and replay.json()["receipt"]["id"] == ticket[0]
    assert terminal(database) == stored

    page.reload(wait_until="networkidle")
    expect(page.locator('[data-tool="confirm"]')).to_contain_text("工单 #1")
    progress = say("帮我查一下刚提交的背包售后工单进度。")
    assert any(item["id"] == ticket[0] and item["order_id"] == ticket[1] and item["status"] == ticket[4]
               for item in observed(progress, "progress")), "刷新后缺少模型查询工单的回执"
    assert ticket[4] in progress["text"]
    assert terminal(database) == stored
    page.screenshot(path=output / "02-progress.png", full_page=True)
    view = state()
    evidence = {
        "validation": "本机 HTTP 测试替身" if fixture else "服务端配置的真实模型",
        "candidate": candidate_version(),
        "state": {"customer": view["customer"], "timeline": view["timeline"]},
        "terminal": stored,
    }
    (output / "web-trace.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--fixture", action="store_true")
    args = parser.parse_args()
    args.output.mkdir(parents=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        try:
            verify(page, args.url.rstrip("/"), args.db, args.output, args.fixture)
        except Exception:
            page.screenshot(path=args.output / "failure.png", full_page=True)
            raise
        finally:
            browser.close()
    print("本机 HTTP 测试替身" if args.fixture else "配置的真实模型", "网页操作与 SQLite 对账通过")


if __name__ == "__main__":
    main()
