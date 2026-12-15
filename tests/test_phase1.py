import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import aftercare
import phase1
from shopping_goal_model import offline_completion


class TraceTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.trace = phase1.Trace(self.root, "B", "sample")
        self.goal = dict(budget=100, deadline=None, version=1)
        self.context = dict(trigger="buyer", missing="deadline")

    def rows(self, name):
        return [json.loads(line) for line in (self.root / (name+".jsonl")).read_text(encoding="utf8").splitlines()]

    def test_intents(self):
        from commerce_agent import query_intents
        import return_service as returns
        self.assertTrue(returns.declared("改成换货"))
        for question in ("不要改成换货", "能否改成换货", "改成换货吗"):
            self.assertFalse(returns.declared(question))
        self.assertTrue({"specs","price","shipping"} <= query_intents("芯片、到手价和运费"))

    def test_retry(self):
        tools = offline_completion([], [{"function":{"parameters":{"properties":{"action":{"enum":["recommend"]}}}}}])
        response = io.BytesIO(json.dumps({"choices":[{"message":tools}], "usage":{
            "prompt_tokens":30, "completion_tokens":4, "prompt_cache_hit_tokens":10}}).encode())
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY":"fake"}, clear=True), self.trace.turn(), \
                patch("aftercare.sleep"), patch("urllib.request.urlopen", side_effect=[TimeoutError(), response]):
            client = aftercare.model_completion_from_env(retry_transient=True)
            self.assertEqual(phase1.select(client, self.context, ("recommend",), self.goal), "recommend")
            phase1.finish(action="recommend")
        a, b = self.rows("calls")
        self.assertEqual(a["decision"], b["decision"])
        self.assertNotEqual(a["request"], b["request"])
        self.assertEqual((a["error"], a["input_tokens"], b["retry"], b["cached_tokens"]), ("TimeoutError", None, 1, 10))

    def test_external_branch(self):
        requests = []
        def other(messages, tools, **kwargs):
            requests.append(phase1.request_id())
            result = offline_completion(messages, tools)
            result["tool_calls"][0]["function"]["arguments"] = '{"action":"read_history"}'
            return result
        with self.trace.turn():
            self.assertEqual(phase1.select(other, self.context, ("ask",), self.goal), "ask")
            phase1.finish(action="ask")
            self.assertEqual(phase1.select(other, self.context, ("recommend","read_history"), self.goal), "read_history")
            phase1.finish(action="read_history")
            with self.assertRaises(ValueError):
                phase1.select(other, self.context, ("recommend",), self.goal)
        self.assertEqual(requests, [r["request"] for r in self.rows("calls")])
        self.assertEqual(self.rows("decisions")[0]["attempts"], 0)
        self.assertTrue(all(r["input_tokens"] is None for r in self.rows("calls")))
        self.assertEqual(self.rows("decisions")[-1]["error"], "ValueError")

    def test_deadline(self):
        import sys
        with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1]/"scripts"), *sys.path]):
            from phase1_score import dual
        def snapshot(count):
            return {"goal_tasks":count,"tasks":[[1,"stall","待核查",1]]*count,"purchase":[[1,"159.00"]]}
        for commits, end, expected in [
            ([1],1,("pass","pass")), ([4],4,("fail","pass")), ([],1,("fail","fail")),
            ([],9,("fail","unknown")), ([1,4],4,("pass","fail"))]:
            window={"offset":3,"state":snapshot(sum(t<=3 for t in commits))}
            self.assertEqual(dual(window,snapshot(len(commits)),end<=8),expected)
        self.assertEqual(dual({"offset":3.01,"state":snapshot(1)},None,False),("unknown","unknown"))

    def test_unknown_group(self):
        with self.assertRaises(KeyError):
            phase1.Trace(self.root, "unknown", "test")
