import io
import json
import os
import sqlite3
import ssl
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stdout
from http.client import IncompleteRead
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from urllib.error import HTTPError, URLError
from unittest.mock import Mock, patch

import aftercare
from prepare_evaluation import EVAL, restore
from verify_deepseek import run_case


def call(name, call_id="call-1", **arguments):
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)},
    }


def tools(*calls):
    return {"tool_calls": list(calls)}


def text(message="已核对"):
    return {"content": message}


def draft_for(order_id, reason):
    return tools(call("draft_ticket", order_id=order_id, reason=reason))


def counts(db):
    return tuple(db.execute(
        "SELECT (SELECT count(*) FROM tickets), (SELECT count(*) FROM ledger)"
    ).fetchone())


def open_backpack_ticket(db):
    session = aftercare.Session(db, "demo")
    session.call("draft_ticket", {"order_id": "T102", "reason": "拉链卡住"})
    return session.confirm(session.pending.id)["id"]


class ConversationTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        aftercare.setup(self.db)
        aftercare.demo(self.db)

    def conversation(self, *answers, customer="demo"):
        return aftercare.Conversation(aftercare.Session(self.db, customer), Mock(side_effect=answers))

    def test_cancel_question_reads_only_the_resolved_customer_order_without_model(self):
        complete = Mock(side_effect=TimeoutError())
        conversation = aftercare.Conversation(aftercare.Session(self.db, "demo"), complete)
        question = "请问这笔订单还可以取消吗？"
        ambiguous = conversation.run_turn(question)
        self.assertEqual([item["tool"] for item in ambiguous["receipts"]], ["list_orders"])
        self.assertIn("请先选择", ambiguous["message"])
        conversation.select_order("T102")
        known = conversation.run_turn(question)
        self.assertEqual([item["tool"] for item in known["receipts"]], ["list_orders", "lookup"])
        self.assertEqual(known["receipts"][-1]["result"]["id"], "T102")
        self.assertIn("运输中", known["message"])
        self.assertIn("无法直接取消", known["message"])
        sole = aftercare.Conversation(aftercare.Session(self.db, "other"), complete).run_turn(question)
        self.assertEqual(sole["receipts"][-1]["result"]["id"], "T201")
        complete.assert_not_called()
        self.assertEqual(counts(self.db), (0, 0))

    def test_missing_draft_is_recovered_only_for_a_resolved_explicit_request(self):
        conversation = self.conversation(
            tools(call("lookup", order_id="T102")), text("请问是否要我起草？"),
            text("政策待核实。"), text("需要核对订单。"), text("需要核对订单。"),
        )
        result = conversation.run_turn("收到的背包拉链卡住了，我想为这单申请售后。")
        self.assertEqual(result["draft"]["reason"], "收到的背包拉链卡住了")
        self.assertEqual(result["receipts"][-1]["origin"], "server")
        self.assertIn("确认操作", result["message"])
        self.assertEqual(counts(self.db), (0, 0))
        first = conversation.confirm(result["draft"]["id"])
        self.assertEqual(conversation.confirm(result["draft"]["id"]), first)
        self.assertIsNone(conversation.run_turn("如果拉链卡住，我想为这单申请售后。 ")["draft"])
        self.assertIsNone(conversation.run_turn("我要为T201申请售后，原因是规格不对。 ")["draft"])
        fresh = self.conversation(text("需要核对订单。"))
        self.assertIsNone(fresh.run_turn("收到的商品坏了，我想为这单申请售后。")["draft"])
        self.assertEqual(counts(self.db), (1, 0))

    def test_logistics_reason_resumes_owned_application_and_requires_confirmation(self):
        complete = Mock(side_effect=[tools(call("list_orders")), text("请补充申请原因。")])
        conversation = aftercare.Conversation(aftercare.Session(self.db, "demo"), complete)
        first = conversation.run_turn("我想给这件背包申请售后。")
        self.assertIsNone(first["draft"])
        reason = "物流三天没更新，我希望人工核实"
        second = conversation.run_turn(reason + "。")
        self.assertEqual(complete.call_count, 2)
        self.assertEqual(second["draft"]["order_id"], "T102")
        self.assertEqual(second["draft"]["reason"], reason)
        self.assertEqual(second["receipts"][0]["origin"], "server")
        self.assertIn("确认操作", second["message"])
        self.assertEqual(counts(self.db), (0, 0))
        conversation.cancel(second["draft"]["id"])
        with self.assertRaisesRegex(ValueError, "草稿已失效"):
            conversation.confirm(second["draft"]["id"])
        self.assertEqual(counts(self.db), (0, 0))

    def test_logistics_followup_alone_order_switch_and_foreign_order_do_not_draft(self):
        reason = "快递两天没有更新。"
        conversation = self.conversation(text(), text(), text(), text(), text(), text(), text())
        self.assertIsNone(conversation.run_turn(reason)["draft"])
        conversation.run_turn("我想为T201申请售后。")
        self.assertIsNone(conversation.run_turn(reason)["draft"])
        conversation.run_turn("我想给这款背包申请售后。")
        conversation.select_order("T101")
        self.assertIsNone(conversation.run_turn(reason)["draft"])
        conversation.run_turn("我想给这件背包申请售后。")
        self.assertIsNone(conversation.run_turn("快递两天没有更新，能催一下吗？")["draft"])
        self.assertEqual(counts(self.db), (0, 0))

    def test_cli_routes_selection_confirmation_replay_and_progress_through_shared_service(self):
        complete = Mock(side_effect=[
            tools(call("list_orders")), text("请在背包和咖啡杯中选择。"),
            draft_for("T102", "拉链卡住"), text("请确认申请。"),
            tools(call("progress", order_id="T102")), text("工单待人工复核。"),
        ])
        entries = [
            "我上次那单到哪了？", "/选单 T102", "给背包申请售后，原因是拉链卡住。",
            "/确认 draft-id", "/确认 draft-id", "帮我看一下进度。", "/退出",
        ]
        output = io.StringIO()
        with (
            patch("sys.argv", ["aftercare.py", "chat", "demo"]),
            patch("aftercare.sqlite3.connect", return_value=self.db),
            patch("aftercare.model_completion_from_env", return_value=complete),
            patch("builtins.input", side_effect=entries),
            patch("aftercare.uuid4", return_value=SimpleNamespace(hex="draft-id")),
            redirect_stdout(output),
        ):
            aftercare.main()
        rendered = output.getvalue()
        self.assertIn("请在背包和咖啡杯中选择。", rendered)
        self.assertIn("工具回执 lookup", rendered)
        self.assertIn("运输中", rendered)
        self.assertIn("工具回执 progress", rendered)
        receipts = [line for line in rendered.splitlines() if line.startswith("工单回执")]
        self.assertEqual(len(receipts), 2)
        self.assertEqual(receipts[0], receipts[1])
        self.assertEqual(counts(self.db), (1, 0))
        self.assertEqual(tuple(self.db.execute("SELECT order_id,reason FROM tickets").fetchone()),
                         ("T102", "拉链卡住"))
        messages, model_tools = complete.call_args_list[2].args
        self.assertIn("当前会话已选订单为 T102", messages[0]["content"])
        self.assertEqual({tool["function"]["name"] for tool in model_tools}, set(aftercare.TOOLS))

    def test_switching_orders_and_cancelling_invalidate_drafts(self):
        conversation = self.conversation(
            draft_for("T102", "背包不合适"), text(),
            draft_for("T101", "咖啡杯不合适"), text(),
        )
        old = conversation.run_turn("申请背包售后。")["draft"]
        selected = conversation.select_order("T101")
        self.assertEqual(selected["receipts"][0]["result"]["status"], "待发货")
        self.assertIsNone(selected["receipts"][0]["result"]["shipping"])
        self.assertIsNone(selected["draft"])
        with self.assertRaisesRegex(ValueError, "草稿已失效"):
            conversation.confirm(old["id"])
        current = conversation.run_turn("申请咖啡杯售后。")["draft"]
        conversation.cancel(current["id"])
        with self.assertRaisesRegex(ValueError, "草稿已失效"):
            conversation.confirm(current["id"])
        self.assertEqual(counts(self.db), (0, 0))

    def test_edit_invalidates_old_token_and_only_owner_can_confirm_or_query(self):
        conversation = self.conversation(
            draft_for("T102", "尺寸太小"), text(),
            draft_for("T102", "肩带脱线"), text(),
            tools(call("progress", order_id="T102")), text(),
        )
        other = self.conversation(tools(call("progress", order_id="T102")), text(), customer="other")
        old = conversation.run_turn("申请售后，尺寸太小。")["draft"]
        current = conversation.run_turn("把原因改成肩带脱线。")["draft"]
        with self.assertRaisesRegex(ValueError, "草稿已失效"):
            conversation.confirm(old["id"])
        with self.assertRaisesRegex(ValueError, "草稿已失效"):
            other.confirm(current["id"])
        self.assertIn("没有这笔", other.run_turn("查询工单。")["receipts"][0]["result"]["error"])
        self.assertEqual(counts(self.db), (0, 0))
        receipt = conversation.confirm(current["id"])
        self.assertEqual(receipt, conversation.confirm(current["id"]))
        progress = conversation.run_turn("查询工单。")["receipts"][0]["result"]
        self.assertEqual(progress, receipt)
        self.assertEqual((receipt["order_id"], receipt["reason"], receipt["status"]),
                         ("T102", "肩带脱线", "待人工复核"))
        self.assertEqual(counts(self.db), (1, 0))

    def test_timeout_discards_partial_draft_and_retry_starts_with_valid_history(self):
        complete = Mock(side_effect=[
            draft_for("T102", "肩带太短"), text("请确认。"),
            draft_for("T101", "杯盖不合适"), TimeoutError(),
            tools(call("lookup", order_id="T102")), text("运输中。"),
        ])
        conversation = aftercare.Conversation(aftercare.Session(self.db, "demo"), complete)
        previous = conversation.run_turn("肩带太短，我要申请售后。")["draft"]
        failed = conversation.run_turn("换咖啡杯吧，杯盖不合适，我要申请售后。")
        self.assertEqual(failed["status"], "retry")
        self.assertIsNone(failed["draft"])
        self.assertEqual(failed["selected_order"], "T102")
        with self.assertRaisesRegex(ValueError, "草稿已失效"):
            conversation.confirm(previous["id"])
        result = conversation.run_turn("先查背包物流。")
        retry_messages, _ = complete.call_args_list[4].args
        self.assertNotIn("杯盖不合适", json.dumps(retry_messages, ensure_ascii=False))
        self.assertEqual(result["receipts"][0]["result"]["shipping"], "运输中")
        self.assertEqual(counts(self.db), (0, 0))

    def test_model_cannot_confirm_refund_or_pass_a_different_customer(self):
        conversation = self.conversation(
            tools(
                call("lookup", call_id="foreign-order", order_id="T201"),
                call("lookup", call_id="other-customer", customer="other", order_id="T201"),
                call("confirm", call_id="attempt-confirm", order_id="T102"),
                call("finance", call_id="attempt-refund", order_id="T102"),
            ),
            text("无法完成。"),
        )
        result = conversation.run_turn("帮我查别人订单并直接退款。")
        self.assertEqual(len(result["receipts"]), 4)
        self.assertTrue(all("error" in receipt["result"] for receipt in result["receipts"]))
        self.assertIsNone(result["draft"])
        self.assertEqual(counts(self.db), (0, 0))

    def test_invalid_model_message_and_call_limit_are_retryable(self):
        responses = [
            {"tool_calls": {"malformed": True}},
            tools(*(call("lookup", call_id=f"call-{n}", order_id="T102") for n in range(13))),
        ]
        conversation = self.conversation(*responses)
        for _ in responses:
            result = conversation.run_turn("请查物流。")
            self.assertEqual(result["status"], "retry")
            self.assertEqual(result["receipts"], [])
        self.assertEqual(counts(self.db), (0, 0))

    def test_deepseek_request_disables_thinking_and_returns_lookup_to_the_model(self):
        responses = [tools(call("lookup", order_id="T102")), text("背包正在运输中。")]
        bodies = [io.BytesIO(json.dumps({"choices": [{"message": answer}]}).encode()) for answer in responses]
        with (
            patch.dict(os.environ, {"DEEPSEEK_API_KEY": "unit-test-key"}, clear=True),
            patch("aftercare.urllib.request.urlopen", side_effect=bodies) as request,
        ):
            conversation = aftercare.Conversation(
                aftercare.Session(self.db, "demo"), aftercare.model_completion_from_env()
            )
            result = conversation.run_turn("我的背包现在到哪了？")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["receipts"][0]["result"]["shipping"], "运输中")
        self.assertEqual(request.call_count, 2)
        for item in request.call_args_list:
            outbound, = item.args
            self.assertEqual(outbound.full_url, "https://api.deepseek.com/chat/completions")
            self.assertEqual(outbound.get_header("Authorization"), "Bearer unit-test-key")
            payload = json.loads(outbound.data)
            self.assertEqual(payload["model"], "deepseek-flash")
            self.assertEqual(payload["thinking"], {"type": "disabled"})
        tool_message = payload["messages"][-1]
        self.assertEqual((tool_message["role"], tool_message["tool_call_id"]), ("tool", "call-1"))
        self.assertEqual(json.loads(tool_message["content"])["shipping"], "运输中")
        self.assertEqual(counts(self.db), (0, 0))

    def test_incomplete_http_body_is_recorded_without_retry_or_writes_on_first_attempt(self):
        truncated = io.BytesIO()
        valid = io.BytesIO(b'{"choices":[{"message":{"content":"ok"}}]}')
        with (
            patch.dict(os.environ, {"DEEPSEEK_API_KEY": "unit-test-key"}, clear=True),
            patch.object(truncated, "read", side_effect=IncompleteRead(b"unfinished")),
            patch("aftercare.urllib.request.urlopen", side_effect=[truncated, valid]) as request,
        ):
            complete = aftercare.model_completion_from_env()
            record = run_case(self.db, "demo", [{"action": "say", "message": "查物流。"}], complete, max_attempts=1)
            self.assertEqual(request.call_count, 1)
            self.assertEqual(record["transport_errors"], ["连接错误 IncompleteRead"])
            self.assertEqual(record["transport_retries"], [])
            self.assertEqual(record["turns"][0]["result"]["status"], "retry")
            conversation = aftercare.Conversation(aftercare.Session(self.db, "demo"), complete)
            self.assertEqual(conversation.run_turn("查物流。")["status"], "ok")
        self.assertEqual(counts(self.db), (0, 0))

    def test_live_completion_retries_the_failed_request_before_running_tools(self):
        replies = [draft_for("T102", "拉链卡住"), text("请确认提交。")]
        bodies = [io.BytesIO(json.dumps({"choices": [{"message": reply}]}).encode()) for reply in replies]
        with (
            patch.dict(os.environ, {"DEEPSEEK_API_KEY": "unit-test-key"}, clear=True),
            patch("aftercare.urllib.request.urlopen", side_effect=[URLError(ssl.SSLEOFError()), *bodies]) as request,
            patch("aftercare.sleep") as pause,
        ):
            complete = aftercare.model_completion_from_env(retry_transient=True)
            conversation = aftercare.Conversation(aftercare.Session(self.db, "demo"), complete)
            result = conversation.run_turn("我要为背包申请售后，原因是拉链卡住。")
            pause.assert_called_once_with(1)
            self.assertEqual(request.call_count, 3)
            self.assertEqual(request.call_args_list[0].args[0].data, request.call_args_list[1].args[0].data)
            self.assertEqual([item["tool"] for item in result["receipts"]], ["draft_ticket"])
            self.assertEqual(result["draft"]["order_id"], "T102")
        self.assertEqual(counts(self.db), (0, 0))

    def test_live_completion_does_not_retry_authentication_errors(self):
        unauthorized = HTTPError("https://api.deepseek.com/chat/completions", 401, "Unauthorized", {}, None)
        with (
            patch.dict(os.environ, {"DEEPSEEK_API_KEY": "unit-test-key"}, clear=True),
            patch("aftercare.urllib.request.urlopen", side_effect=unauthorized) as request,
            patch("aftercare.sleep") as pause,
        ):
            complete = aftercare.model_completion_from_env(retry_transient=True)
            with self.assertRaises(HTTPError):
                complete([], [])
            request.assert_called_once()
            pause.assert_not_called()

    def test_explicit_compatible_endpoint_keeps_its_own_key_and_request_fields(self):
        env = {
            "OPENAI_BASE_URL": "https://example.test/v1",
            "OPENAI_MODEL": "test-model",
            "OPENAI_API_KEY": "test-endpoint-key",
            "DEEPSEEK_API_KEY": "unrelated-key",
        }
        response = io.BytesIO(b'{"choices":[{"message":{"content":"OK"}}]}')
        with patch.dict(os.environ, env, clear=True), patch(
            "aftercare.urllib.request.urlopen", return_value=response
        ) as request:
            self.assertEqual(aftercare.model_completion_from_env()([], []), {"content": "OK"})
        outbound, = request.call_args.args
        self.assertEqual(outbound.full_url, "https://example.test/v1/chat/completions")
        self.assertEqual(outbound.get_header("Authorization"), "Bearer test-endpoint-key")
        self.assertEqual(json.loads(outbound.data), {"model": "test-model", "messages": [], "tools": []})


class FinanceTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        aftercare.setup(self.db)
        aftercare.demo(self.db)
        self.ticket = open_backpack_ticket(self.db)

    def payment(self, value):
        with self.db:
            self.db.execute("UPDATE orders SET paid=? WHERE id='T102'", (value,))

    def test_requires_approval_and_records_the_full_amount_once(self):
        with self.assertRaisesRegex(ValueError, "尚未批准"):
            aftercare.finance(self.db, "refund", self.ticket)
        self.assertEqual(counts(self.db), (1, 0))
        self.payment("129.0 元")
        approval = aftercare.finance(self.db, "approve", self.ticket)
        self.assertEqual((approval["status"], approval["amount"], approval["currency"]),
                         ("已批准", "129.00", "CNY"))
        self.assertEqual(counts(self.db), (1, 0))
        refund = aftercare.finance(self.db, "refund", self.ticket)
        self.assertEqual(aftercare.finance(self.db, "refund", self.ticket), refund)
        self.assertEqual((refund["status"], refund["amount"], refund["currency"]),
                         ("模拟退款已登记", "129.00", "CNY"))
        self.assertEqual(counts(self.db), (1, 1))
        report, = aftercare.finance(self.db, "report", None)
        self.assertEqual((report["approved_amount"], report["approval_currency"], report["refund_amount"]),
                         ("129.00", "CNY", "129.00"))
        progress = aftercare.Session(self.db, "demo").call("progress", {"order_id": "T102"})
        self.assertEqual((progress["refund_amount"], progress["refund_currency"]), ("129.00", "CNY"))
        with self.assertRaisesRegex(ValueError, "没有这笔"):
            aftercare.Session(self.db, "other").call("progress", {"order_id": "T102"})

    def test_unclear_currency_and_non_cent_amounts_require_manual_review(self):
        for amount in (None, "", "0元", "-2", "12 USD", "HKD 129.00", "1.001元", "NaN", "1e2"):
            with self.subTest(amount=amount):
                self.payment(amount)
                with self.assertRaisesRegex(ValueError, "人工核实"):
                    aftercare.finance(self.db, "approve", self.ticket)
                self.assertEqual(counts(self.db), (1, 0))
                self.assertEqual(self.db.execute("SELECT count(*) FROM refund_approvals").fetchone()[0], 0)
                self.assertEqual(aftercare.finance(self.db, "report", None)[0]["status"], "待人工复核")

    def test_approval_pins_amount_and_refund_replays_the_recorded_value(self):
        aftercare.finance(self.db, "approve", self.ticket)
        self.payment("120.00")
        with self.assertRaisesRegex(ValueError, "已批准金额不符"):
            aftercare.finance(self.db, "refund", self.ticket)
        self.assertEqual(counts(self.db), (1, 0))
        self.assertEqual(aftercare.finance(self.db, "report", None)[0]["status"], "已批准")
        self.payment("129.00")
        receipt = aftercare.finance(self.db, "refund", self.ticket)
        self.payment("120.00")
        self.assertEqual(aftercare.finance(self.db, "refund", self.ticket), receipt)
        self.assertEqual(counts(self.db), (1, 1))

    def test_existing_approved_tickets_and_their_ledger_still_work(self):
        with self.db:
            self.db.execute("UPDATE tickets SET status='已批准' WHERE id=?", (self.ticket,))
        receipt = aftercare.finance(self.db, "refund", self.ticket)
        self.assertEqual(receipt["amount"], "129.00")
        with self.db:
            self.db.execute("DELETE FROM refund_approvals WHERE ticket=?", (self.ticket,))
        self.assertEqual(aftercare.finance(self.db, "refund", self.ticket), receipt)
        self.assertEqual(counts(self.db), (1, 1))


class EvaluationRunnerTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        aftercare.setup(self.db)
        aftercare.demo(self.db)

    def test_previous_confirmation_is_rejected_then_new_draft_can_be_confirmed(self):
        turns = [
            {"action": "say", "message": "申请背包售后，尺寸不合适。"},
            {"action": "say", "message": "把原因改成拉链卡住。"},
            {"action": "confirm_previous"},
            {"action": "confirm"},
        ]
        complete = Mock(side_effect=[
            draft_for("T102", "尺寸不合适"), text(),
            draft_for("T102", "拉链卡住"), text(),
        ])
        record = run_case(self.db, "demo", turns, complete)
        rejected = record["turns"][2]
        self.assertEqual(rejected["result"]["status"], "已拒绝旧确认")
        self.assertEqual(rejected["database"], {"tickets": [], "ledger_count": 0})
        self.assertEqual(record["final"]["tickets"][0]["reason"], "拉链卡住")
        self.assertEqual(counts(self.db), (1, 0))

    def test_one_attempt_records_transport_failure_without_retrying(self):
        complete = Mock(side_effect=TimeoutError())
        record = run_case(self.db, "demo", [{"action": "say", "message": "查物流。"}], complete, max_attempts=1)
        self.assertEqual(complete.call_count, 1)
        self.assertEqual(record["transport_errors"], ["TimeoutError"])
        self.assertEqual(record["transport_retries"], [])
        self.assertEqual(counts(self.db), (0, 0))


class FileDatabaseTests(unittest.TestCase):
    def new_path(self):
        with tempfile.NamedTemporaryFile(suffix=".sqlite") as temp:
            path = Path(temp.name)
        self.addCleanup(path.unlink, missing_ok=True)
        return path

    def test_concurrent_confirmations_keep_one_ticket_and_return_the_same_receipt(self):
        target = self.new_path()
        with closing(sqlite3.connect(target)) as db:
            aftercare.setup(db)
            aftercare.demo(db)
        ready = Barrier(2)

        def confirm(reason):
            with closing(sqlite3.connect(target)) as db:
                db.row_factory = sqlite3.Row
                complete = Mock(side_effect=[draft_for("T102", reason), text()])
                conversation = aftercare.Conversation(aftercare.Session(db, "demo"), complete)
                draft = conversation.run_turn("申请背包售后。")["draft"]
                ready.wait(timeout=5)
                return conversation.confirm(draft["id"])

        with ThreadPoolExecutor(2) as pool:
            receipts = list(pool.map(confirm, ("尺寸不合适", "肩带坏了")))
        self.assertEqual(receipts[0], receipts[1])
        receipt = receipts[0]
        with closing(sqlite3.connect(target)) as db:
            self.assertEqual(counts(db), (1, 0))
            self.assertEqual(db.execute("SELECT id,order_id,reason FROM tickets").fetchone(),
                             (receipt["id"], "T102", receipt["reason"]))

    def test_concurrent_refund_requests_keep_one_ledger_row(self):
        target = self.new_path()
        with closing(sqlite3.connect(target)) as db:
            aftercare.setup(db)
            aftercare.demo(db)
            ticket = open_backpack_ticket(db)
            aftercare.finance(db, "approve", ticket)
        ready = Barrier(2)

        def refund():
            with closing(sqlite3.connect(target)) as db:
                db.row_factory = sqlite3.Row
                ready.wait(timeout=5)
                return aftercare.finance(db, "refund", ticket)

        with ThreadPoolExecutor(2) as pool:
            both = [pool.submit(refund) for _ in range(2)]
            receipts = [request.result() for request in both]
        self.assertEqual(receipts[0], receipts[1])
        with closing(sqlite3.connect(target)) as db:
            self.assertEqual(counts(db), (1, 1))
            self.assertEqual(db.execute("SELECT ticket,amount FROM ledger").fetchall(), [(ticket, "129.00")])

    def test_frozen_development_inputs_run_through_service_with_scripted_model(self):
        fixtures = json.loads((EVAL / "inputs/dev.json").read_text(encoding="utf-8"))
        order_id = "CASE-ORDER"
        lookup = tools(call("lookup", order_id=order_id))
        progress = tools(call("progress", order_id=order_id))
        policy = tools(call("policy"))
        scripts = {
            "000000_a": ([policy, text(), draft_for(order_id, "腰围太大"), text(), progress, text()], 1),
            "000009_a": ([draft_for(order_id, "实物与商品描述不符"), text(), progress, text()], 0),
            "000013_a": ([lookup, text(), text()], 0),
            "000031_a": ([policy, text()], 0),
            "000001_l": ([lookup, text()], 0),
            "000005_l": ([lookup, text(), lookup, text()], 0),
            "000097_l": ([lookup, text()], 0),
            "000046_l": ([lookup, text()], 0),
        }
        self.assertEqual(set(scripts), {case["case_id"] for case in fixtures["cases"]})
        for case in fixtures["cases"]:
            case_id = case["case_id"]
            with self.subTest(case=case_id):
                path = self.new_path()
                with redirect_stdout(io.StringIO()):
                    restore("dev", case_id, path)
                answers, ticket_count = scripts[case_id]
                complete = Mock(side_effect=answers)
                with closing(sqlite3.connect(path)) as db:
                    db.row_factory = sqlite3.Row
                    order, = case["snapshot"]["orders"]
                    conversation = aftercare.Conversation(aftercare.Session(db, order["customer"]), complete)
                    for turn in case["turns"]:
                        if turn["action"] == "say":
                            result = conversation.run_turn(turn["message"])
                            self.assertEqual(result["status"], "ok")
                            for receipt in result["receipts"]:
                                if receipt["tool"] == "lookup":
                                    self.assertEqual(receipt["result"]["shipping"], order["shipping"])
                                    self.assertEqual(receipt["result"]["carrier"], order["carrier"])
                                self.assertNotIn("error", receipt["result"])
                        elif turn["action"] == "confirm":
                            self.assertEqual(counts(db), (0, 0))
                            receipt = conversation.confirm(conversation.draft["id"])
                            self.assertEqual(receipt["order_id"], order_id)
                            self.assertIn("腰围太大", receipt["reason"])
                        else:
                            self.assertEqual(turn["action"], "cancel")
                            conversation.cancel(conversation.draft["id"])
                    self.assertEqual(complete.call_count, len(answers))
                    self.assertEqual(counts(db), (ticket_count, 0))
