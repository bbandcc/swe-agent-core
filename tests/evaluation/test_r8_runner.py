"""Exercise the public command with fake HTTP and a guest boundary double."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx

from agent.runtime import AgentCodeRevision, AgentRevisionStatus
from scripts.r8_ablation import run
from tests.evaluation.test_native_r6_profiles import _synthetic_task_and_logs, _make_package_repo


class R8RunnerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.out = self.root / "cohort"
        self.price, self.env, self.ci = [self.root / k for k in ("prices", "env", "receipt")]
        self.env.write_text("DEEPSEEK_API_KEY=sk-fixture-no-provider\n")
        self.rates = dict(date=datetime.now(timezone(timedelta(hours=8))).date().isoformat(),
                          source="https://api-docs.deepseek.com/zh-cn/quick_start/pricing/",
                          currency="CNY", model="deepseek-v4-flash", cache_hit="0.04",
                          cache_miss="2.00", output="8.00", balance_cny="2")
        self.price.write_text(json.dumps(self.rates))
        self.receipt = dict(kind="EXACT_PUBLIC_PUSH_AND_CI_RECEIPT", private_source_sha="a"*40,
                            public_commit_sha="b"*40, target="https://github.com/bbandcc/swe-agent-core",
                            ci_run_id=60000000000, ci_status="completed", ci_conclusion="success",
                            ubuntu_conclusion="success", windows_conclusion="success")
        self.ci.write_text(json.dumps(self.receipt))
        self.enterContext(patch("agent.evaluation.r8_controls.detect_agent_code_revision",
                                return_value=AgentCodeRevision("a"*40, AgentRevisionStatus.KNOWN)))
        self.enterContext(patch("httpx.HTTPTransport.handle_request", side_effect=AssertionError("network")))
        self.enterContext(patch("agent.evaluation.native_nontls_lease.command", side_effect=AssertionError("docker")))
        self.calls = []
        self.enterContext(patch("agent.evaluation.r8_runner.load_panel", return_value=self.panel()))
        self.enterContext(patch("agent.evaluation.r8_runner.open_transport",
                                side_effect=lambda: httpx.MockTransport(self.provider)))
        self.enterContext(patch("agent.evaluation.native_nontls_container.observe", self.observe))

    def invoke(self, arm="C0", budget="0.8"):
        report = run(["--real", "--confirm-real", "--arm", arm, "--cohort-dir", str(self.out),
                      "--env-file", str(self.env), "--ci-receipt", str(self.ci),
                      "--budget-cny", budget, "--price-snapshot", str(self.price)])
        self.assertNotIn("sk-fixture", json.dumps(report))
        return report

    def test_denials_are_pre_dispatch(self):
        for key, value in (("cache_miss", "1"), ("cache_hit", "0"), ("output", "7.99"),
                           ("date", "2020-01-01"), ("balance_cny", "0"), ("model", "foreign")):
            self.price.write_text(json.dumps({**self.rates, key: value}))
            self.assertEqual(self.invoke()["reason"], "invalid_price")
        self.price.write_text(json.dumps(self.rates))
        for key in ("private_source_sha", "windows_conclusion", "ubuntu_conclusion"):
            self.ci.write_text(json.dumps({**self.receipt, key: "other"}))
            self.assertEqual(self.invoke()["reason"], "invalid_ci")
        self.ci.write_text(json.dumps(self.receipt))
        self.env.write_text("DEEPSEEK_API_KEY=sk-fixture\nDEEPSEEK_API_KEY=other")
        self.assertEqual(self.invoke()["reason"], "invalid_env")
        self.assertFalse(self.out.exists())
        self.assertFalse(self.calls)

    def test_budget_cannot_reserve(self):
        result = self.invoke(budget="0.114687")
        self.assertEqual((result["status"], result["api_requests"]), ("NOT_STARTED", 0))
        self.assertFalse(self.calls)

    def panel(self):
        from agent.evaluation.r8_runner import Work
        from agent.evaluation.r8_controls import PANEL
        items = []
        for pins, sha in PANEL:
            task, test_patch, _, _ = _synthetic_task_and_logs(pins.key)
            def bundle(root, profile):
                path = root / "baseline"
                _make_package_repo(path, profile.candidate_policy.editable_prefixes[0])
                return path, {}
            items.append(Work(replace(task, base_commit=sha), "Update solve.", test_patch, bundle))
        return items

    def provider(self, request):
        self.calls.append(request)
        if not hasattr(self, "replies"):
            raise httpx.ReadTimeout("sk-fixture")
        reply = next(self.replies)
        message = {"role": "assistant", "content": None}
        if isinstance(reply, tuple):
            message["tool_calls"] = [{"id": "answer", "type": "function", "function": {
                "name": reply[0], "arguments": json.dumps(reply[1])}}]
        else:
            message["content"] = reply
        return httpx.Response(200, json={
            "id": "fixture", "object": "chat.completion", "created": 1, "model": "deepseek-v4-flash",
            "choices": [{"index": 0, "message": message,
                         "finish_reason": "tool_calls" if "tool_calls" in message else "stop"}],
            "usage": getattr(self, "usage", {"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70})})

    def observe(self, prepared, lease, *, pins, **kwargs):
        from agent.evaluation.native_generic_candidate import validate_guest
        _, _, before, after = _synthetic_task_and_logs(pins.key)
        edits = json.loads((prepared.inputs / "candidate.json").read_bytes())
        passed = len(lease["containers"]) == 0 and any(
            "return 3" in p.read_text() for p in (prepared.directory / "sealed").rglob("core.py"))
        payload = dict(phase="completed", candidate_import_verified=True, cleanup_children=True,
                       source_unchanged=True, candidate_sha256=prepared.candidate_sha256,
                       environment_sha256=prepared.environment_sha256, exit_code=0 if passed else 1,
                       native_log=after if passed else before, native_stderr="",
                       edits={e["path"]: e["after"] for e in edits})
        validate_guest(prepared, payload, execution_deadline=kwargs["execution_deadline"])
        (prepared.directory / "guest-result.json").write_text(json.dumps(payload))
        return dict(status="OBSERVED", cleanup_complete=True, creation_unknown=False, gate_released=True)

    def test_unknown_retains_reservation_and_stops(self):
        report = self.invoke()
        self.assertEqual(report["status"], "STOPPED", report)
        self.assertEqual(report["started"], 1)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(report["api_requests"], 1)
        self.assertEqual(report["usage_coverage"], 0)
        self.assertEqual(report["conservative_cny"], "UNKNOWN")
        wire = self.calls[0].content
        expected = 4 * len(wire) + 512 * (len(json.loads(wire)["messages"]) + 1) + 24576
        self.assertEqual(report["held_microcny"], expected)
        self.assertEqual(self.invoke()["reason"], "invalid_cohort")
        self.assertEqual(json.loads((self.out / "summary.json").read_bytes()), json.loads(json.dumps(report)))

    def test_cohort_allows_smaller_reservations_until_balance_too_low(self):
        self.replies = self.panel_replies()
        self.usage = {"prompt_tokens": 3200, "completion_tokens": 2000, "total_tokens": 5200}
        report = self.invoke(budget="0.114688")
        self.assertEqual(report["stop_reason"], "budget_exhausted", report)
        self.assertIn(report["api_requests"], (3, 4))
        self.assertEqual(report["started"], 1)
        self.assertEqual(report["held_microcny"], 0)
        self.assertEqual(report["conservative_cny"], {3: "0.0672", 4: "0.0896"}[report["api_requests"]])

    def panel_replies(self, invalid=()):
        def replies():
            for index, (pins, _) in enumerate(PANEL):
                package = REVIEWED_RUNNER_PROFILES[pins.key].candidate_policy.editable_prefixes[0]
                yield ("ResearchStep", {"reasoning":"inspect", "hypothesis":"check solve"})
                yield ("ResearchEvaluation", {"reasoning":"yes", "is_valid":True})
                yield "update solve"
                if invalid:
                    bad = invalid[index].replace("PACKAGE", package)
                    yield bad
                yield json.dumps({"tasks":[{"file_path": package + "/core.py", "logical_task":"solve",
                                             "atomic_tasks":[{"atomic_task":"update solve"}]}]})
                for old in (1, 2):
                    yield "review"
                    yield f"<<<<<<< SEARCH\n    return {old}\n=======\n    return {old+1}\n>>>>>>> REPLACE"
        from agent.evaluation.r8_controls import PANEL
        from agent.evaluation.native_generic_runner import REVIEWED_RUNNER_PROFILES
        return replies()

    def test_plan_format_correction(self):
        task = dict(file_path="PACKAGE/core.py", logical_task="solve", atomic_tasks=[dict(atomic_task="edit")])
        self.replies = self.panel_replies([
            json.dumps(dict(tasks=[task, task])),
            json.dumps(dict(tasks=[dict(task, atomic_tasks=[])])),
            '{"tasks": "broken "quote""}',
            'null',
        ])
        report = self.invoke("C4")
        self.assertEqual(report["resolved"], 4)
        self.assertEqual(report["api_requests"], 36)
        plans = [json.loads(r.content) for r in self.calls if b'response_format' in r.content]
        self.assertEqual([r["response_format"] for r in plans], [{"type": "json_object"}] * 8)
        for retry in plans[1::2]:
            self.assertIn("Regenerate", retry["messages"][-1]["content"])

    def test_plan_correction_is_bounded_and_scope_is_terminal(self):
        def replies():
            for bad in ('null', '{"tasks":[{"file_path":"../outside.py","logical_task":"solve",'
                                 '"atomic_tasks":[{"atomic_task":"edit"}]}]}') * 2:
                yield ("ResearchStep", {"reasoning":"inspect", "hypothesis":"check solve"})
                yield ("ResearchEvaluation", {"reasoning":"yes", "is_valid":True})
                yield "review"
                yield bad
                if bad == 'null':
                    yield 'null'
        self.replies = replies()
        report = self.invoke()
        self.assertEqual([len(t["requests"]) for t in report["trials"]], [5, 4, 5, 4])
        self.assertEqual(report["resolved"], 0)

    def test_unknown_plan_usage_stops_without_correction_and_preserves_hold(self):
        self.replies = self.panel_replies(["null"] * 4)

        def unknown_plan(request):
            if b'"response_format"' in request.content:
                self.usage = {}
            return self.provider(request)

        with patch("agent.evaluation.r8_runner.open_transport",
                   return_value=httpx.MockTransport(unknown_plan)):
            report = self.invoke()
        self.assertEqual((report["status"], report["stop_reason"]), ("STOPPED", "unknown_spend"))
        self.assertEqual((report["started"], report["api_requests"], len(self.calls)), (1, 4, 4))
        wire = self.calls[-1].content
        hold = 4 * len(wire) + 512 * (len(json.loads(wire)["messages"]) + 1) + 24576
        self.assertEqual(report["held_microcny"], hold)
        self.assertEqual(report["trials"][0]["requests"][-1]["conservative_cny"], "UNKNOWN")

    def test_plan_correction_stops_at_budget_or_deadline(self):
        from agent.runtime.durable import start_run
        from agent.runtime.trajectory import JsonlEventSink

        append_event = JsonlEventSink.append_once

        for reason in ("model_request_limit_exceeded", "deadline_exceeded"):
            with self.subTest(reason=reason):
                self.out = self.root / reason
                self.calls.clear()
                self.replies = self.panel_replies(["null"] * 4)
                expensive = reason == "model_request_limit_exceeded"
                incoming, outgoing = (1000, 2000) if expensive else (50, 20)
                self.usage = {"prompt_tokens": incoming, "completion_tokens": outgoing,
                              "total_tokens": incoming + outgoing}
                now = 0.0

                def expire_after_invalid_plan(sink, event):
                    nonlocal now
                    result = append_event(sink, event)
                    # Advance after capture so expiry applies to correction admission.
                    if not expensive and event.event_type == "model" and (
                        event.error or {}
                    ).get("code") == "model_output_invalid":
                        now = 1200.0
                    return result

                def start_with_clock(*args, **kwargs):
                    return start_run(*args, **kwargs, clock=lambda: now)

                with patch("agent.evaluation.r8_native.start_run", side_effect=start_with_clock), patch.object(
                    JsonlEventSink, "append_once", expire_after_invalid_plan
                ):
                    report = self.invoke(budget="0.114688")
                self.assertEqual((report["status"], report["stop_reason"]), ("STOPPED", "budget_exhausted"))
                self.assertEqual((report["started"], report["api_requests"], len(self.calls)), (1, 4, 4))
                self.assertIn(b'"response_format"', self.calls[-1].content)
                trial = report["trials"][0]
                self.assertEqual(trial["reason"], reason)
                self.assertFalse(trial["graph_completed"])
                self.assertFalse(trial["resolved"])
                self.assertEqual(report["held_microcny"], 0)

    def test_strict_plan_json_rejects_duplicate_keys_and_nonfinite_values(self):
        valid = ('{"tasks":[{"file_path":"PACKAGE/core.py","logical_task":"solve",'
                 '"atomic_tasks":[{"atomic_task":"edit"}]}]')
        self.replies = self.panel_replies([
            '{"tasks":[],' + valid[1:] + '}',
            valid + ',"unused":NaN}',
            valid + ',"unused":Infinity}',
            valid + ',"unused":-Infinity}',
        ])
        report = self.invoke("C4")
        self.assertEqual((report["status"], report["resolved"], report["api_requests"]),
                         ("COMPLETED", 4, 36))
        plans = [json.loads(r.content) for r in self.calls if b'"response_format"' in r.content]
        self.assertEqual(len(plans), 8)
        self.assertTrue(all("Regenerate" in plan["messages"][-1]["content"] for plan in plans[1::2]))

    def test_invalid_plan_scope_is_unresolved_and_reports_native_audit_failure(self):
        invalid = ('{"tasks":[{"file_path":"../outside.py","logical_task":"solve",'
                   '"atomic_tasks":[{"atomic_task":"edit"}]}]}')
        self.replies = iter([
            ("ResearchStep", {"reasoning": "inspect", "hypothesis": "check solve"}),
            ("ResearchEvaluation", {"reasoning": "yes", "is_valid": True}),
            "review",
            invalid,
        ] * 4)
        report = self.invoke()
        self.assertEqual((report["status"], report["resolved"], report["api_requests"]),
                         ("COMPLETED", 0, 16))
        for trial in report["trials"]:
            self.assertEqual(trial["state"], "finished")
            self.assertEqual(trial["reason"], "model_output_invalid")
            self.assertEqual(trial["audit_issues"], ("native_audit_inputs_invalid",))
            self.assertEqual(trial["cleanup"], "CLEANED")
            for field in ("graph_completed", "accepted", "audited", "resolved"):
                self.assertFalse(trial[field], field)

    def test_panel_with_repair_binds_real_receipts(self):
        self.replies = self.panel_replies()
        report = self.invoke("C4")
        self.assertEqual(report["resolved"], 4, report)
        self.assertEqual(report["repair_converted"], 4)
        self.assertEqual(report["api_requests"], 32)
        self.assertEqual(report["usage_coverage"], 1)
        for trial in report["trials"]:
            self.assertEqual(trial["seal"], "owner_sealed")
            self.assertEqual(trial["edits"], ("first", "first"))
            self.assertTrue(trial["audited"])
            self.assertEqual(trial["checked_sha256"], trial["final_sha256"])
            self.assertTrue(trial["run_config_digest"])

    def test_dispatch_digests_keep_arms_separate_and_reject_dirty_revision(self):
        with patch("agent.evaluation.r8_controls.detect_agent_code_revision",
                   return_value=AgentCodeRevision(None, AgentRevisionStatus.UNKNOWN, "dirty")):
            self.assertEqual(self.invoke()["reason"], "invalid_ci")
        self.assertFalse(self.out.exists())
        identities = set()
        for i in range(5):
            self.out = self.root / f"arm-{i}"
            result = self.invoke(f"C{i}")
            self.assertEqual(result["api_requests"], 1)
            self.assertEqual(result["stop_reason"], "unknown_spend")
            self.assertEqual(result["resolved"], 0)
            identities.add(result["semantic_config_digest"])
            self.assertTrue(result["trials"][0]["run_config_digest"])
        self.assertEqual(len(identities), 5)

    def limited_trials(self, budget):
        # Isolate the per-trial request stop from the arm balance check.
        self.replies = iter([("ResearchStep", {"reasoning": "inspect", "hypothesis": "check solve"})] * 4)
        self.usage = {"prompt_tokens": 2000, "completion_tokens": 2000, "total_tokens": 4000}
        with patch("agent.evaluation.trial_spend.MAX_REQUESTS", 1):
            return self.invoke(budget=budget)

    def test_single_trial_cap_independent_of_cohort(self):
        report = self.limited_trials("0.40")
        self.assertIsNone(report["stop_reason"])
        self.assertEqual(report["started"], 4)
        self.assertEqual([len(row["requests"]) for row in report["trials"]], [1, 1, 1, 1])
        self.assertEqual(report["conservative_cny"], "0.08")

    def test_next_trial_requires_one_full_reservation(self):
        # The next trial starts at exactly 114,688 micro-CNY remaining.
        for budget, started in (("0.134688", 2), ("0.134687", 1)):
            with self.subTest(budget=budget):
                self.out = self.root / budget
                report = self.limited_trials(budget)
                self.assertEqual(report["started"], started)
                self.assertEqual(report["api_requests"], started)
                self.assertEqual(report["stop_reason"], "budget_exhausted")

    def test_unknown_cleanup_invalidates_acceptance(self):
        with patch("agent.evaluation.native_nontls_lease.recover",
                   return_value={"status": "UNKNOWN", "cleanup_complete": False}):
            self.replies = iter([("ResearchStep", {"reasoning":"inspect", "hypothesis":"check solve"})])
            result = self.invoke(budget="0.114688")
        self.assertEqual(result["trials"][0]["cleanup"], "UNKNOWN")
        self.assertFalse(result["trials"][0]["resolved"])
        self.assertEqual(result["started"], 1)

    def test_dirty_source_after_material_preflight_is_refused(self):
        clean = AgentCodeRevision("a"*40, AgentRevisionStatus.KNOWN)
        dirty = AgentCodeRevision(None, AgentRevisionStatus.UNKNOWN, "dirty")
        with patch("agent.evaluation.r8_controls.detect_agent_code_revision", side_effect=[clean, dirty]):
            answer = self.invoke()
        self.assertEqual(answer["status"], "NOT_STARTED")
        self.assertFalse(self.out.exists())
        self.assertEqual(self.calls, [])

    def test_summary_failure_returns_unknown_spend_without_retry(self):
        original = Path.open

        def fail_summary(path, *args, **kwargs):
            if path == self.out / "summary.json":
                raise OSError("sk-fixture")
            return original(path, *args, **kwargs)

        with patch.object(Path, "open", fail_summary):
            answer = self.invoke()
        self.assertEqual(answer["status"], "STOPPED")
        self.assertEqual(answer["report_error"], "summary_write_failed")
        self.assertEqual(answer["conservative_cny"], "UNKNOWN")
        self.assertEqual(len(self.calls), 1)

    def test_invalid_private_panel_does_not_consume_budget(self):
        with patch("agent.evaluation.r8_runner.load_panel", return_value=self.panel()[:-1]):
            self.assertEqual(self.invoke()["status"], "NOT_STARTED")
        self.assertFalse(self.calls)
        self.assertFalse(self.out.exists())
