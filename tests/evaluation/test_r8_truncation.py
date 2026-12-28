"""Offline HTTP through the installed SDK, durable graph and native owner."""
import json
import sqlite3
from unittest.mock import patch

import httpx

from agent.evaluation import native_nontls_lease as ownership
from tests.evaluation.test_r8_runner import R8Fixture


class TruncationTests(R8Fixture):
    truncate_at = 4

    def provider(self, request):
        body = super().provider(request).json()
        if hasattr(self, "incident"):
            incoming, outgoing, reasoning = self.incident[len(self.calls)-1]
            body["usage"] = dict(prompt_tokens=incoming, completion_tokens=outgoing, total_tokens=incoming+outgoing,
                                 completion_tokens_details=dict(reasoning_tokens=reasoning))
            body["choices"][0]["message"]["content"] = None
        if self.truncate_at is None or len(self.calls) == self.truncate_at:
            body["choices"][0]["finish_reason"] = "length"
        return httpx.Response(200, json=body)

    def test_c6_architect_fourth_request_length(self):
        self.replies = self.panel_replies(inspect_file=True)
        self.finish = "stop"
        self.incident = [(1444, 397, 158), (840, 864, 675), (1949, 124, 23), (2042, 4096, 4096)]
        report = self.invoke("C6", "0.131072")
        row = json.loads((self.out / "trial-1.json").read_bytes())
        self.assertEqual(row["reason"], "model_output_truncated")
        self.assertEqual((row["state"], row["cleanup"], row["seal"]), ("finished", "CLEANED", "owner_sealed"))
        self.assertEqual(report["stop_reason"], "budget_exhausted")
        self.assertEqual((report["started"], report["finished"], report["resolved"]), (1, 1, 0))
        self.assertEqual((report["api_requests"], report["held_microcny"], report["conservative_cny"]),
                         (4, 0, "0.056398"))
        self.assertEqual((report["known_input_tokens"], report["known_output_tokens"],
                          report["known_reasoning_tokens"]), (6275, 5481, 4952))
        self.assertEqual(report["stage_usage"]["architect"]["finish_reasons"], {"tool_calls": 3, "length": 1})

        trace = next(self.out.glob("*/runtime/events.jsonl"))
        failures = [e for e in map(json.loads, trace.read_bytes().splitlines())
                    if e["event_type"] == "model" and e["status"] == "failed"]
        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0]["error"]["code"], row["reason"])
        self.assertEqual(failures[0]["usage"]["output_tokens"], 4096)
        spend = next(self.out.glob("*/spend/trial.jsonl"))
        events = [json.loads(line) for line in spend.read_bytes().splitlines()][1:]
        self.assertEqual([e["event"] for e in events], ["RESERVED", "SETTLED"] * 4)
        for held, paid in zip(events[::2], events[1::2]):
            self.assertEqual(held["microcny"], paid["microcny"] + paid["released_microcny"])
        self.assertEqual(events[-1]["microcny"], 36852)
        for path in self.out.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"private-test-reasoning", path.read_bytes())

    def test_recovery_failure_keeps_original_reason_and_stops(self):
        self.replies = self.panel_replies()
        recover = ownership.recover

        def fail_after_exit(*args, **kwargs):
            report = recover(*args, **kwargs)
            if report["status"] != "OWNER_ACTIVE":
                raise OSError("sk-fixture")
            return report

        with patch.object(ownership, "recover", fail_after_exit):
            result = self.invoke()
        row = json.loads((self.out / "trial-1.json").read_bytes())
        self.assertEqual(row["reason"], "model_output_truncated")
        self.assertEqual((row["cleanup"], row["seal"], row["resolved"]), ("UNKNOWN", "", False))
        self.assertEqual((result["started"], result["stop_reason"]), (1, "cleanup_unsealed"))
        self.assertIn("native_recovery_failed", row["audit_issues"])

    def test_ordinary_cleanup_cannot_replace_original_owner_seal(self):
        self.replies = self.panel_replies()
        with patch.object(ownership, "seal_terminal", side_effect=OSError("sk-fixture")):
            report = self.invoke()
        lease = json.loads(next(self.out.glob("*/owner/lease.json")).read_bytes())
        self.assertTrue(lease["cleanup_complete"])
        row = report["trials"][0]
        self.assertEqual((row["reason"], row["cleanup"], row["seal"]), ("model_output_truncated", "UNKNOWN", ""))
        self.assertIn("native_seal_unconfirmed", row["audit_issues"])
        self.assertEqual((report["started"], report["stop_reason"]), (1, "cleanup_unsealed"))

    def test_fake_graph_proof_cannot_replace_live_seal(self):
        self.replies = self.panel_replies()
        with patch("agent.evaluation.native_generic_runner.GenericNoTlsNativeRunner.finalize_resources",
                   return_value=dict(profile="sphinx8435", status="CLEANED", code="owner_sealed")):
            report = self.invoke()
        self.assertEqual(report["stop_reason"], "cleanup_unsealed")
        self.assertEqual(report["trials"][0]["reason"], "model_output_truncated")
        self.assertFalse(report["trials"][0]["seal"])

    def test_truncated_tool_arguments_are_not_executed(self):
        self.replies = self.panel_replies(inspect_file=True)
        self.truncate_at = 3
        report = self.invoke("C6", "0.131072")
        self.assertEqual(report["api_requests"], 3)
        self.assertEqual(report["trials"][0]["reason"], "model_output_truncated")
        trace = next(self.out.glob("*/runtime/events.jsonl"))
        self.assertFalse(any(e["event_type"] == "tool" for e in map(json.loads, trace.read_bytes().splitlines())))

    def test_truncated_structured_step_is_unresolved_and_next_task_can_start(self):
        self.truncate_at = None
        self.replies = iter([("ResearchStep", {"reasoning":"inspect", "hypothesis":"read"})] * 4)
        report = self.invoke("C6", "0.131332")
        self.assertEqual(report["started"], 2)
        self.assertEqual(report["trials"][0]["reason"], "model_output_truncated")
        self.assertEqual(report["trials"][1]["reason"], "model_output_truncated")
        self.assertEqual((report["finished"], report["api_requests"], report["resolved"]), (2, 2, 0))
        self.assertEqual(report["stop_reason"], "budget_exhausted")

    def test_contradictory_reasoning_holds_once_and_stops(self):
        self.truncate_at = 1
        self.replies = self.panel_replies()
        self.usage = dict(prompt_tokens=50, completion_tokens=20, reasoning_tokens=20,
                          completion_tokens_details=dict(reasoning_tokens=19))
        report = self.invoke("C6")
        self.assertEqual((report["started"], report["api_requests"], report["stop_reason"]), (1, 1, "unknown_spend"))
        self.assertEqual(report["conservative_cny"], "UNKNOWN")
        spend = next(self.out.glob("*/spend/trial.jsonl"))
        events = [json.loads(line) for line in spend.read_bytes().splitlines()]
        self.assertEqual([e["event"] for e in events], ["POLICY", "RESERVED", "UNKNOWN"])
        self.assertEqual(report["held_microcny"], events[1]["microcny"])

    def test_missing_checkpoint_cannot_be_replaced_by_recovery(self):
        self.replies = self.panel_replies()
        connect = sqlite3.connect

        def fail_readonly(db, *args, **kwargs):
            if str(db).endswith("checkpoints.sqlite?mode=ro"):
                raise sqlite3.OperationalError("sk-fixture")
            return connect(db, *args, **kwargs)

        with patch.object(sqlite3, "connect", fail_readonly):
            report = self.invoke()
        row = report["trials"][0]
        self.assertEqual((row["reason"], row["cleanup"], row["seal"]), ("model_output_truncated", "UNKNOWN", ""))
        self.assertIn("native_checkpoint_failed", row["audit_issues"])
        self.assertEqual(report["stop_reason"], "cleanup_unsealed")

    def test_unexpected_graph_error_and_recovery_failure_are_both_recorded(self):
        from agent.evaluation import r8_native

        def crash(*args, **kwargs):
            self.enterContext(patch.object(ownership, "recover", side_effect=RuntimeError("sk-fixture")))
            raise ValueError("sk-fixture")

        with patch.object(r8_native, "start_run", crash):
            report = self.invoke()
        self.assertEqual((report["stop_reason"], report["started"], report["finished"]),
                         ("native_execution_failed", 1, 0))
        row = report["trials"][0]
        self.assertEqual((row["cleanup"], row["seal"]), ("UNKNOWN", ""))
        self.assertIn("native_graph_failed", row["audit_issues"])
        self.assertIn("native_recovery_failed", row["audit_issues"])
        self.assertTrue(json.loads(next(self.out.glob("*/owner/lease.json")).read_bytes())["closed"])

    def test_transport_close_failure_does_not_replace_model_reason(self):
        class BrokenClose(httpx.MockTransport):
            def close(self):
                raise OSError("sk-fixture")

        self.replies = self.panel_replies()
        with patch("agent.evaluation.r8_runner.open_transport", return_value=BrokenClose(self.provider)):
            report = self.invoke()
        row = report["trials"][0]
        self.assertEqual(row["reason"], "model_output_truncated")
        self.assertEqual((row["cleanup"], row["seal"]), ("UNKNOWN", ""))
        self.assertIn("trial_exit_failed", row["audit_issues"])
        self.assertEqual((report["started"], report["api_requests"], report["held_microcny"]), (1, 4, 0))
        self.assertEqual(report["stop_reason"], "native_execution_failed")

    def test_missing_journal_seal_stops_even_when_checkpoint_and_memory_match(self):
        self.replies = self.panel_replies()
        save = ownership.save_lease

        def drop_seal(lease, *, pins):
            journal = dict(lease)
            journal.pop("terminal_seal", None)
            save(journal, pins=pins)

        with patch.object(ownership, "save_lease", drop_seal):
            report = self.invoke("C6", "0.131072")
        row = report["trials"][0]
        self.assertEqual((row["reason"], row["cleanup"], row["seal"]), ("model_output_truncated", "UNKNOWN", ""))
        self.assertEqual(report["stop_reason"], "cleanup_unsealed")
