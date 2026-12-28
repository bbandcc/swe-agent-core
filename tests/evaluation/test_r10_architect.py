"""Synthetic graph runs through SDK and HTTP doubles only."""
import json

import httpx

from tests.evaluation.test_r8_runner import R8Fixture


class ArchitectArms(R8Fixture):
    def run_one(self, arm, limit="0.131072"):
        self.replies = self.panel_replies(inspect_file=True)
        self.finish = "stop"
        report = self.invoke(arm, limit)
        self.assertEqual(report["resolved"], 1, report["trials"][0])
        self.assertEqual(report["trials"][0]["seal"], "owner_sealed")
        return [json.loads(r.content) for r in self.calls]

    def test_extraction_allowance(self):
        self.assertEqual(self.invoke("C10", "0.147455")["reason"], "insufficient_reservation")
        self.assertFalse(self.calls)
        calls = self.run_one("C10", "0.147456")
        self.assertEqual([r["max_tokens"] for r in calls], [4096]*3 + [6144] + [4096]*3)
        report = json.loads((self.out / "summary.json").read_bytes())
        self.assertEqual(report["policy"]["plan_max_output_tokens"], 6144)
        self.assertEqual(report["stage_usage"]["extract_implementation_plan"]["requests"], 1)
        self.assertEqual(report["held_microcny"], 0)
        journal = next(self.out.glob("*/spend/trial.jsonl"))
        rows = list(map(json.loads, journal.read_bytes().splitlines()))[1:]
        self.assertEqual(len(rows), 14)
        for i, (held, paid) in enumerate(zip(rows[::2], rows[1::2]), 1):
            policy = json.loads((journal.parent / f"request-{i:03}.jsonl").read_bytes().splitlines()[0])
            self.assertEqual(held["stage"], report["trials"][0]["requests"][i-1]["stage"])
            self.assertEqual(paid["stage"], policy["stage"])
            self.assertEqual(held["stage"], paid["stage"])
            self.assertEqual(policy["max_output_tokens"], calls[i-1]["max_tokens"])
            self.assertEqual(held["microcny"], 2*policy["max_input_tokens"] + 8*policy["max_output_tokens"])
            self.assertEqual(held["microcny"], paid["released_microcny"] + paid["microcny"])

    def test_projected_search_reaches_plan(self):
        replies = list(self.panel_replies(inspect_file=True))
        replies[2] = ("search_keyword_in_directory", {"directory": ".", "search_term": "solve"})
        self.replies = iter(replies)
        self.finish = "stop"
        report = self.invoke("C9", "0.131072")
        self.assertEqual(report["resolved"], 1)
        plan = json.loads(self.calls[3].content)
        result, = [m["content"] for m in plan["messages"] if "[UNTRUSTED PRIOR TOOL" in m["content"]]
        self.assertIn("search_keyword_in_directory", result)
        self.assertIn("core.py", result)
        page = json.loads(result.partition("\ncontent: ")[2])
        self.assertTrue(page["results"])
        self.assertNotIn("content", page)
        self.assertTrue(all(len(r.content) <= 16384 for r in self.calls))

    def test_unsupported_plan_cannot_reach_developer(self):
        unsupported = json.dumps(dict(status="no_changes", no_change_reason="insufficient evidence", tasks=[]))
        self.replies = self.panel_replies([unsupported]*4)
        report = self.invoke("C8", "0.131072")
        row = report["trials"][0]
        self.assertEqual((row["edits"], row["resolved"], row["seal"]), ((), False, "owner_sealed"))
        self.assertEqual(report["api_requests"], 4)
        self.assertEqual(row["reason"], "model_output_invalid")

    def test_check_only(self):
        calls = self.run_one("C7")
        self.assertIn("one short reason", str(calls[1]["messages"]))
        self.assertIn("ResearchEvaluation", str(calls[1]["tools"]))
        self.assertIn("Example only", str(calls[3]["messages"]))

    def test_plan_only(self):
        calls = self.run_one("C8")
        self.assertIn("critic research evaluator", str(calls[1]["messages"]))
        plan = str(calls[3]["messages"])
        for term in ("UNTRUSTED", "core.py", "symbol", "byte offset", "insufficient", "no_changes"):
            self.assertIn(term, plan)
        self.assertNotIn("Example only", plan)
        self.assertEqual(calls[3]["response_format"], {"type": "json_object"})
        self.assertTrue(all(r["max_tokens"] == 4096 for r in calls))


class StageFailures(R8Fixture):
    fail_at = 4
    excess = 0

    def provider(self, request):
        response = super().provider(request).json()
        if len(self.calls) == self.fail_at:
            counts = json.loads(request.content)["max_tokens"] + self.excess
            response["usage"] = dict(prompt_tokens=50, completion_tokens=counts,
                                     completion_tokens_details=dict(reasoning_tokens=counts))
            response["choices"][0]["finish_reason"] = "length"
        return httpx.Response(200, json=response)

    def truncated(self, index):
        self.fail_at = index
        self.replies = self.panel_replies(inspect_file=True)
        self.finish = "stop"
        report = self.invoke("C10", "0.147456")
        row = report["trials"][0]
        self.assertEqual((report["api_requests"], report["resolved"], row["edits"]), (index, 0, ()))
        self.assertEqual((row["cleanup"], row["seal"]), ("CLEANED", "owner_sealed"))
        self.assertEqual(row["reason"], "model_output_truncated")
        self.assertEqual(report["held_microcny"], 0)
        self.assertEqual(report["known_reasoning_tokens"], 6144 if index == 4 else 4096)
        for path in self.out.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"private-test-reasoning", path.read_bytes())

    def test_check_truncated(self):
        self.truncated(2)

    def test_plan_truncated_even_if_json_parseable(self):
        self.truncated(4)

    def test_tool_truncated(self):
        self.truncated(3)
        trace = next(self.out.glob("*/runtime/events.jsonl"))
        self.assertFalse(any(e["event_type"] == "tool" for e in map(json.loads, trace.read_bytes().splitlines())))

    def test_edit_truncated(self):
        self.truncated(7)

    def test_overreported_extraction_stops_batch(self):
        self.excess = 1
        self.replies = self.panel_replies(inspect_file=True)
        report = self.invoke("C10")
        self.assertEqual((report["started"], report["api_requests"], report["stop_reason"]), (1, 4, "unknown_spend"))
        self.assertEqual(report["conservative_cny"], "UNKNOWN")
        journal = next(self.out.glob("*/spend/trial.jsonl"))
        held, unknown = list(map(json.loads, journal.read_bytes().splitlines()))[-2:]
        self.assertEqual(unknown["event"], "UNKNOWN")
        self.assertEqual(unknown["stage"], "extract_implementation_plan")
        self.assertEqual(report["held_microcny"], held["microcny"])
