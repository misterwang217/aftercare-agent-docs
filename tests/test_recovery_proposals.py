"""Synthetic proposals only. Exercise the same goal service as the portal."""
import json
from pathlib import Path
import tempfile
import unittest
import phase1
import shopping_goal_model as model
import shopping_goal_demo as demo
import shopping_goals as goals
import synthetic_demo


def answer(action):
    return {"tool_calls":[{"id":"stub","function":{"name":"choose_goal_action",
            "arguments":json.dumps({"action":action})}}]}


class ProposalTests(unittest.TestCase):
    def test_rejection_reasons(self):
        actions = ("read_delivery","read_preferences")
        for action in actions:
            self.assertEqual(model.validate_proposal(answer(action), actions), action)
        invalid = {code:answer("read_delivery") for code in model.ISSUES}
        invalid["call_count"]["tool_calls"] *= 2
        invalid["call_shape"]["tool_calls"][0].pop("id")
        invalid["tool_name"]["tool_calls"][0]["function"]["name"]="other"
        invalid["arguments_json"]["tool_calls"][0]["function"]["arguments"]="{"
        invalid["arguments_shape"]=answer(actions)
        invalid["action_enum"]=answer("recommend")
        for reason, result in invalid.items():
            with self.subTest(reason=reason), self.assertRaises(ValueError) as caught:
                model.validate_proposal(result,actions)
            self.assertEqual(phase1.proposal_issue(caught.exception),reason)

    def test_second_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            synthetic_demo.build(root/"seed")
            for group in ("D","E"):
                for fault in ("call_count","tool_name","action_enum","read_preferences","read_delivery"):
                    with self.subTest(group=group,fault=fault):
                        path=root/(group+fault)
                        path.mkdir()
                        dbfile=path/"case.sqlite"
                        dbfile.write_bytes((root/"seed/commerce.sqlite").read_bytes())
                        trace=phase1.Trace(path,group,"test")
                        seen=[]
                        def client(messages,tools,**kwargs):
                            allowed=tools[0]["function"]["parameters"]["properties"]["action"]["enum"]
                            seen.append(allowed)
                            if len(seen)!=2:
                                return answer(allowed[0])
                            self.assertEqual(allowed,["read_delivery","read_preferences"])
                            self.assertIn("不并行调用",messages[0]["content"])
                            result=answer(fault if fault in allowed else "read_delivery")
                            if fault=="call_count":
                                result["tool_calls"]*=2
                            if fault=="tool_name":
                                result["tool_calls"][0]["function"]["name"]="invalid-private-text"
                            return answer("recommend") if fault=="action_enum" else result
                        with demo.connect(dbfile) as db,trace.turn():
                            before=db.execute("SELECT count(*) FROM orders").fetchone()[0]
                            goals.buyer_message(db,"BUY-001","想买个200元以内的保温杯，周四晚上 8 点前收到",client)
                            rec=goals.owned(db,"BUY-001")["recommendation"]
                            self.assertEqual(db.execute("SELECT count(*) FROM orders").fetchone()[0],before)
                            data=(path/"decisions.jsonl").read_text(encoding="utf8")
                            self.assertNotIn("invalid-private-text",data)
                            if fault in model.ISSUES:
                                self.assertEqual(len(seen),2)
                                self.assertFalse(rec)
                                self.assertEqual(json.loads(data.splitlines()[-1])["issue"],fault)
                            else:
                                self.assertTrue(rec)
