"""Synthetic graph runs through SDK and HTTP doubles only."""
import hashlib
import json

import httpx

from tests.evaluation.test_r8_runner import R8Fixture
from tests.evaluation.test_r8_terminal import latest_checkpoint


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

    def test_c11_preserves_search_and_read_in_native_plan(self):
        replies = list(self.panel_replies(inspect_file=True))
        replies.insert(2, ("search_keyword_in_directory", {"directory": ".", "search_term": "solve"}))
        self.replies = iter(replies)
        self.finish = "stop"
        report = self.invoke("C11", "0.114688")
        self.assertEqual(report["resolved"], 1, report["trials"][0])
        self.assertTrue(report["policy"]["compact_exchanges"])
        requests = [json.loads(r.content) for r in self.calls]
        self.assertTrue(all(r["max_tokens"] == 2048 and r["thinking"]["type"] == "disabled"
                            for r in requests))
        plan = requests[4]["messages"]
        evidence = [m["content"] for m in plan if m["content"].startswith("[UNTRUSTED EVIDENCE]")]
        search, page = [json.loads(text.partition("\ncontent: ")[2]) for text in evidence]
        self.assertTrue(search["results"])
        self.assertNotIn("content", search)
        self.assertIn("solve", page["content"])
        self.assertNotIn("CONTEXT OMITTED", str(plan))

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
        runtime = next(self.out.glob("*/runtime"))
        events = [json.loads(line) for line in (runtime / "events.jsonl").read_bytes().splitlines()]
        model_failures = [e for e in events if e["event_type"] == "model" and e["status"] == "failed"]
        expected_message = "Repository plan rejected: reason=plan_status; task_index=none."
        self.assertEqual(len(model_failures), 1)
        self.assertEqual(model_failures[0]["error"]["code"], "model_output_invalid")
        self.assertEqual(model_failures[0]["error"]["message_digest"],
                         hashlib.sha256(json.dumps(expected_message, ensure_ascii=False).encode("utf-8")).hexdigest())
        self.assertEqual(row["requests"][-1]["stage"], "extract_implementation_plan")
        self.assertEqual(report["stage_usage"]["extract_implementation_plan"]["requests"], 1)
        self.assertEqual(report["stage_usage"]["research"]["requests"], 0)
        self.assertEqual(report["stage_usage"]["edit"]["requests"], 0)
        record = json.loads(next((runtime / "records").glob("*.json")).read_bytes())
        with latest_checkpoint(runtime, record["identity"]["thread_id"]) as cp:
            values = cp["channel_values"]
            self.assertEqual(values["runtime_message"], expected_message)
            self.assertFalse(values.get("retry_plan", False))

    def test_first_step_plain_markdown_without_tool_call_fails_closed_and_seals(self):
        self.replies = iter(["## Analysis\nprivate-markdown-body\n## Verdict\nHypothesis: inspect core.py"] * 4)
        self.finish = "stop"
        report = self.invoke("C8", "0.131072")
        row = report["trials"][0]
        self.assertEqual((report["api_requests"], report["resolved"], report["held_microcny"]), (1, 0, 0))
        self.assertEqual((row["reason"], row["edits"], row["cleanup"], row["seal"]),
                         ("model_output_invalid", (), "CLEANED", "owner_sealed"))
        wire = json.loads(self.calls[0].content)
        self.assertEqual(wire["tool_choice"], "required")
        self.assertEqual(wire["thinking"], {"type": "enabled"})
        first_prompt = "\n".join(m["content"] for m in wire["messages"])
        for forbidden in ("## Analysis", "## Reasoning", "## Verdict", "Hypothesis:"):
            self.assertNotIn(forbidden, first_prompt)
        self.assertIn("ResearchStep", first_prompt)
        runtime = next(self.out.glob("*/runtime"))
        failures = [e for e in map(json.loads, (runtime / "events.jsonl").read_bytes().splitlines())
                    if e["event_type"] == "model" and e["status"] == "failed"]
        expected_message = "Structured output invalid: schema=ResearchStep; reason=missing_tool_call."
        self.assertEqual(len(failures), 1)
        self.assertEqual(row["requests"][0]["stage"], "plan_next_step")
        self.assertEqual(report["stage_usage"]["plan_next_step"]["requests"], 1)
        self.assertEqual(failures[0]["error"]["code"], "model_output_invalid")
        self.assertEqual(failures[0]["error"]["message_digest"],
                         hashlib.sha256(json.dumps(expected_message, ensure_ascii=False).encode("utf-8")).hexdigest())
        record = json.loads(next((runtime / "records").glob("*.json")).read_bytes())
        with latest_checkpoint(runtime, record["identity"]["thread_id"]) as cp:
            self.assertEqual(cp["channel_values"]["runtime_message"], expected_message)
        for path in self.out.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"private-markdown-body", path.read_bytes())

    def test_check_only(self):
        calls = self.run_one("C7")
        check_prompt = str(calls[1]["messages"])
        self.assertIn("one short reason", check_prompt)
        self.assertIn("ResearchEvaluation", check_prompt)
        self.assertIn("ResearchEvaluation", str(calls[1]["tools"]))
        self.assertIn("Example only", str(calls[3]["messages"]))

    def test_plan_only(self):
        calls = self.run_one("C8")
        first_prompt = str(calls[0]["messages"])
        for forbidden in ("## Analysis", "## Reasoning", "## Verdict", "Hypothesis:"):
            self.assertNotIn(forbidden, first_prompt)
        self.assertIn("ResearchStep", first_prompt)
        check_prompt = str(calls[1]["messages"])
        self.assertIn("critic research evaluator", check_prompt)
        self.assertIn("ResearchEvaluation", check_prompt)
        plan = str(calls[3]["messages"])
        for term in ("UNTRUSTED", "core.py", "symbol", "byte offset", "no_changes",
                     "already fully implemented", "Never use `no_changes` to report research gaps"):
            self.assertIn(term, plan)
        self.assertNotIn("If evidence is insufficient", plan)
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
