"""Exercise the public command with fake HTTP and a guest boundary double."""
from dataclasses import asdict, replace
from hashlib import sha256
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx

from agent.runtime import AgentCodeRevision, AgentRevisionStatus
from scripts.r8_ablation import run
from tests.evaluation.test_repository_runtime import invalid_thinking_history
from tests.evaluation.test_native_r6_profiles import _synthetic_task_and_logs, _make_package_repo


class R8Fixture(unittest.TestCase):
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

    def invoke(self, arm="C0", budget="0.8", extra=()):
        report = run(["--real", "--confirm-real", "--arm", arm, "--cohort-dir", str(self.out),
                      "--env-file", str(self.env), "--ci-receipt", str(self.ci),
                      "--budget-cny", budget, "--price-snapshot", str(self.price), *extra])
        self.assertNotIn("sk-fixture", json.dumps(report))
        return report

    def panel(self, selected=None):
        from agent.evaluation.r8_runner import Work
        from agent.evaluation.r8_controls import PANEL
        items = []
        for pins, sha in selected or PANEL:
            task, test_patch, _, _ = _synthetic_task_and_logs(pins.key)
            def bundle(root, profile):
                path = root / "baseline"
                _make_package_repo(path, profile.candidate_policy.editable_prefixes[0])
                from agent.evaluation.r8_inputs import Materials
                return Materials(path, {})
            items.append(Work(replace(task, base_commit=sha), "Update solve.", test_patch, bundle))
        return items

    def provider(self, request):
        self.calls.append(request)
        if invalid_thinking_history(json.loads(request.content)):
            return httpx.Response(400, json={"error": {"message": "invalid thinking history"}})
        if not hasattr(self, "replies"):
            raise httpx.ReadTimeout("sk-fixture")
        reply = next(self.replies)
        message = {"role": "assistant", "content": None}
        if hasattr(self, "finish"):
            message["reasoning_content"] = "private-test-reasoning"
        if isinstance(reply, tuple):
            message["tool_calls"] = [{"id": f"answer-{len(self.calls)}", "type": "function", "function": {
                "name": reply[0], "arguments": json.dumps(reply[1])}}]
        else:
            message["content"] = reply
        finish = getattr(self, "finish", "stop") if str(reply).startswith("<<<<<<<") else "stop"
        return httpx.Response(200, json={
            "id": "fixture", "object": "chat.completion", "created": 1, "model": "deepseek-v4-flash",
            "choices": [{"index": 0, "message": message,
                         "finish_reason": "tool_calls" if "tool_calls" in message else finish}],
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

    def panel_replies(self, invalid=(), *, inspect_file=False, direct=False):
        def replies():
            for index, (pins, _) in enumerate(PANEL):
                package = REVIEWED_RUNNER_PROFILES[pins.key].candidate_policy.editable_prefixes[0]
                yield ("ResearchStep", {"reasoning":"inspect", "hypothesis":"check solve"})
                yield ("ResearchEvaluation", {"reasoning":"yes", "is_valid":True})
                read = ("get_raw_file_content", {"file_path": package + "/core.py"})
                if inspect_file:
                    yield read
                else:
                    yield "update solve"
                if invalid:
                    bad = invalid[index].replace("PACKAGE", package)
                    yield bad
                yield json.dumps({"tasks":[{"file_path": package + "/core.py", "logical_task":"solve",
                                             "atomic_tasks":[{"atomic_task":"update solve"}]}]})
                for old, new in ([(1, 3)] if inspect_file or direct else [(1, 2), (2, 3)]):
                    if inspect_file:
                        yield read
                    yield "review"
                    yield f"<<<<<<< SEARCH\n    return {old}\n=======\n    return {new}\n>>>>>>> REPLACE"
        from agent.evaluation.r8_controls import PANEL
        from agent.evaluation.native_generic_runner import REVIEWED_RUNNER_PROFILES
        return replies()


class R8RunnerTests(R8Fixture):
    def test_adjacent_case_rejections_are_sealed_and_do_not_stop_panel(self):
        from agent.evaluation.r8_controls import PANEL

        rejected = {pins.key for pins, _ in PANEL[:2]}

        def observe(prepared, lease, *, pins, **kwargs):
            result = self.observe(prepared, lease, pins=pins, **kwargs)
            path = prepared.directory / "guest-result.json"
            payload = json.loads(path.read_bytes())
            if pins.key in rejected and payload["edits"]:
                payload.update(native_log="", exit_code=1)
                path.write_text(json.dumps(payload))
                result["status"] = "CASE_REJECTED"
            return result

        self.replies = self.panel_replies(direct=True)
        with patch("agent.evaluation.native_nontls_container.observe", observe):
            report = self.invoke()
        self.assertEqual(report["started"], len(PANEL), report["stop_reason"])
        for row in report["trials"][:2]:
            self.assertEqual(row["reason"], "candidate_post_rejected")
            self.assertEqual((row["cleanup"], row["seal"]), ("CLEANED", "owner_sealed"))
            self.assertEqual(row["infra_error"], "")
            self.assertFalse(row["accepted"])
            self.assertFalse(row["resolved"])

    def test_c6_usage_and_start_reserve(self):
        self.assertEqual(self.invoke("C6", "0.131071")["reason"], "insufficient_reservation")
        self.assertFalse(self.out.exists())
        self.replies = self.panel_replies()
        self.finish = "length"
        self.usage = dict(prompt_tokens=50, completion_tokens=20, completion_tokens_details=dict(reasoning_tokens=12))
        report = self.invoke("C6", "0.131072")
        self.assertEqual(report["started"], 1, report)
        row = report["trials"][0]
        self.assertEqual((row["reason"], row["edits"], row["resolved"]), ("model_output_truncated", (), False))
        self.assertEqual(report["stage_usage"]["edit"]["known_reasoning_tokens"], 12, report)
        saved = json.loads((self.out / "summary.json").read_bytes())
        self.assertEqual(saved["known_reasoning_tokens"], 12 * len(self.calls))
        self.assertEqual(saved["stage_usage"], report["stage_usage"])
        self.assertEqual(report["stage_usage"]["edit"]["finish_reasons"], {"length": 1})
        self.assertEqual(report["known_reasoning_tokens"], len(self.calls) * 12)
        for call in self.calls:
            data = json.loads(call.content)
            self.assertEqual((data["thinking"], data["max_tokens"]), ({"type": "enabled"}, 4096))
        for path in self.out.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"private-test-reasoning", path.read_bytes())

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

    def test_thinking_rejects_invalid_history(self):
        for message in (dict(role="assistant", content="inspect"), dict(role="tool", tool_call_id="lost")):
            request = httpx.Request("POST", "https://fixture.invalid", json=dict(
                thinking=dict(type="enabled"), tools=[dict(type="function")], messages=[message]))
            self.assertEqual(self.provider(request).status_code, 400)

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

    def test_c6_multiround_tool_evidence(self):
        self.replies = self.panel_replies(inspect_file=True)
        self.finish = "stop"
        report = self.invoke("C6", "0.131072")
        self.assertEqual(report["resolved"], 1, report)
        evidence = []
        for request in self.calls:
            self.assertLessEqual(len(request.content), 16384)
            self.assertNotIn(b"reasoning_content", request.content)
            self.assertNotIn(b"private-test-reasoning", request.content)
            body = json.loads(request.content)
            self.assertEqual(body["thinking"]["type"], "enabled")
            for message in body["messages"]:
                self.assertIn(message["role"], ("system", "user"))
                if "[UNTRUSTED PRIOR TOOL OBSERVATIONS]" in message["content"]:
                    self.assertEqual(message["role"], "user")
                    for token in ("get_raw_file_content", "file_path", "core.py", "return "):
                        self.assertIn(token, message["content"])
                    evidence.append(bool(body.get("tools")))
        self.assertEqual(evidence, [False, True, False])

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
            self.assertEqual(trial["audit_issues"], ("no_native_attempts",))
            self.assertEqual(trial["cleanup"], "CLEANED")
            for field in ("graph_completed", "accepted", "audited", "resolved"):
                self.assertFalse(trial[field], field)

    def test_format_retry_and_rejection_breakdown(self):
        def replies():
            source = self.panel_replies()
            for index in range(4):
                for _ in range(5):
                    yield next(source)
                valid = next(source)
                next(source)
                next(source)
                if index == 1:
                    yield "private"
                    yield valid
                elif index == 0:
                    yield valid.replace("return 2", "return 1")
                elif index == 2:
                    yield valid.replace("return 1", "return 9")
                else:
                    yield valid.replace("=======", "=======\n=======")
                    yield "private"

        self.replies = replies()
        report = self.invoke("C5")
        counts = report["edit_breakdown"]
        self.assertEqual(counts["noop"], 1)
        self.assertEqual(counts["match_rejected"], 1)
        self.assertEqual(counts["invalid_model_response"], 3)
        self.assertEqual(counts["parse.missing_markers"], 2)
        self.assertEqual(counts["parse.multiple_separators"], 1)
        self.assertEqual(report["edits"]["corrected"], 1)
        self.assertEqual(report["stage_usage"]["edit"]["requests"], 6)

    def test_last_dispatch_is_an_edit_and_next_is_refused(self):
        def replies():
            source = self.panel_replies()
            for _ in range(4):
                for _ in range(3):
                    yield next(source)
                plan = json.loads(next(source))
                # Four planning requests leave 16 edits. The first file commits,
                # the second lacks its final request even with no research.
                task = plan["tasks"][0]
                task["atomic_tasks"] *= 9
                plan["tasks"].append(dict(task, file_path=task["file_path"].replace("core.py", "__init__.py"),
                                          atomic_tasks=task["atomic_tasks"][:8]))
                yield json.dumps(plan)
                for _ in range(4):
                    next(source)
                for prefix, count in (("    return ", 9), ("VALUE = ", 7)):
                    for i in range(1, count + 1):
                        yield f"<<<<<<< SEARCH\n{prefix}{i}\n=======\n{prefix}{i+1}\n>>>>>>> REPLACE"
        self.replies = replies()
        report = self.invoke()
        for trial in report["trials"]:
            self.assertEqual(len(trial["requests"]), 20)
            self.assertEqual(trial["requests"][-1]["stage"], "edit")
            self.assertEqual(trial["reason"], "model_request_limit_exceeded")
            self.assertTrue(trial["checked_sha256"])
            self.assertEqual(trial["checked_sha256"], trial["final_sha256"])
            self.assertFalse(trial["accepted"])
            self.assertEqual(trial["seal"], "owner_sealed")

    def test_panel_with_repair_binds_real_receipts(self):
        self.replies = self.panel_replies()
        report = self.invoke("C4")
        self.assertEqual(report["resolved"], 4, report)
        self.assertEqual(report["repair_converted"], 4)
        self.assertEqual(report["api_requests"], 32)
        for stage in ("research", "edit"):
            usage = report["stage_usage"][stage]
            self.assertEqual((usage["requests"], usage["known_input_tokens"],
                              usage["known_output_tokens"]), (8, 400, 160))
            self.assertEqual(usage["finish_reasons"], {"stop": 8})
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

    def main_batch(self, batch="B1", cap="2.40", arm="C0", ledger=None):
        return self.invoke(arm, extra=["--cohort", "main16", "--batch", batch,
                                       "--ledger-dir", str(ledger or self.root / "ledger"),
                                       "--global-budget-cny", cap])

    def test_main_rejects_overlapping_directories_before_writes(self):
        from argparse import Namespace
        from agent.evaluation.r8_controls import LedgerRefusal, slot_ledger

        parent = self.root / "parent"
        parent.mkdir()
        repo = parent / "repo"
        repo.mkdir()
        ledger = self.root / "ledger"
        ledger.mkdir()
        self.enterContext(patch("agent.evaluation.r8_controls.ROOT", repo))
        before = set(self.root.rglob("*"))
        for directory, dest in ((ledger, ledger / "child"),
                                (ledger, ledger / "main16-slots.jsonl"),
                                (self.out / "nested", self.out),
                                (parent, self.out)):
            with self.subTest(directory=directory, dest=dest):
                self.out = dest
                report = self.main_batch(ledger=directory)
                self.assertEqual(report["status"], "NOT_STARTED")
                self.assertEqual(report["reason"], "invalid_ledger")
                with self.assertRaisesRegex(LedgerRefusal, "invalid_ledger"):
                    with slot_ledger(Namespace(ledger_dir=directory), Namespace(directory=dest)):
                        self.fail("unsafe ledger opened")
                self.assertEqual(set(self.root.rglob("*")), before)

    def test_slot_ledger_direct_path_rejection(self):
        from argparse import Namespace
        from agent.evaluation.r8_controls import LedgerRefusal, slot_ledger
        repo = self.root / "parent" / "repo"
        repo.mkdir(parents=True)
        self.enterContext(patch("agent.evaluation.r8_controls.ROOT", repo))
        before = set(self.root.rglob("*"))
        for bad in (repo / "inside", repo.parent, self.root / "bad.", self.root / "bad "):
            for dest, ledger in ((bad, self.out), (self.out, bad)):
                with self.assertRaises(LedgerRefusal):
                    with slot_ledger(Namespace(ledger_dir=ledger), Namespace(directory=dest, ledger_dir=ledger)):
                        self.fail("unsafe ledger opened")
                self.assertEqual(set(self.root.rglob("*")), before)

    def test_device_paths_are_rejected_before_ledger_side_effects(self):
        from argparse import Namespace
        from agent.evaluation.r8_controls import LedgerRefusal, slot_ledger

        repo = self.root / "repo"
        repo.mkdir()
        self.enterContext(patch("agent.evaluation.r8_controls.ROOT", repo))
        before = set(self.root.rglob("*"))
        with (patch.object(Path, "mkdir", side_effect=AssertionError("mkdir reached")) as mkdir,
              patch("agent.evaluation.r8_controls.BatchJournalLock",
                    side_effect=AssertionError("lock reached")) as lock):
            for prefix in ("\\\\?\\", "\\\\.\\", "//?/", "//./"):
                ledger = Path(prefix + str(repo / "ledger_probe"))
                with self.subTest(prefix=prefix):
                    args = Namespace(ledger_dir=ledger, batch="B1")
                    approval = Namespace(directory=self.out, ledger_dir=ledger)
                    with self.assertRaisesRegex(LedgerRefusal, "invalid_ledger"):
                        with slot_ledger(args, approval):
                            self.fail("device ledger opened")
                    self.assertEqual(self.main_batch(ledger=ledger)["reason"], "invalid_ledger")
            mkdir.assert_not_called()
            lock.assert_not_called()
        self.assertEqual(set(self.root.rglob("*")), before)

    def test_main_gates(self):
        for kwargs in (dict(batch="B5"), dict(ledger=Path.cwd()), dict(cap="NaN"),
                       dict(cap="0.114687"), *(dict(arm=f"C{i}") for i in range(1, 7))):
            with self.subTest(**kwargs):
                self.assertEqual(self.main_batch(**kwargs)["status"], "NOT_STARTED")
        self.assertFalse(self.calls)
        self.assertFalse(self.out.exists())

    def test_unknown_blocks_other_batches(self):
        report = self.main_batch()
        self.assertEqual(report["stop_reason"], "unknown_spend")
        journal = self.root / "ledger/main16-slots.jsonl"
        claim, finish = map(json.loads, journal.read_bytes().splitlines())
        self.assertEqual((claim["event"], finish["event"]), ("CLAIMED", "FINISHED"))
        self.assertTrue(finish["unknown"])
        self.assertEqual(finish["held_microcny"], report["held_microcny"])
        self.out = self.root / "second"
        self.assertEqual(self.main_batch("B2")["reason"], "unknown_spend")
        self.assertEqual(len(self.calls), 1)

    def test_main_shared_budget_and_slot_lock(self):
        from agent.evaluation.r8_controls import BATCHES
        self.usage = {"prompt_tokens": 2000, "completion_tokens": 2000, "total_tokens": 4000}
        self.replies = iter([("ResearchStep", {"reasoning":"inspect", "hypothesis":"test"})] * 12)
        with patch("agent.evaluation.r8_runner.load_panel", side_effect=self.panel), patch(
                "agent.evaluation.trial_spend.MAX_REQUESTS", 1):
            for batch, prior, count in (("B1", 0, 4), ("B2", 80000, 4), ("B3", 160000, 1)):
                self.out = self.root / batch
                report = self.main_batch(batch, "0.274688")
                self.assertEqual(report["started"], count, report)
                summary = report["global_ledger_summary"]
                self.assertEqual(summary["prior_settled_microcny"], prior)
                self.assertEqual(summary["global_remaining_microcny"], 274688-prior-count*20000)
                self.assertEqual([r["task"] for r in report["trials"]], [p.task_id for p, _ in BATCHES[batch]])
            self.assertEqual(report["stop_reason"], "budget_exhausted")
            self.out = self.root / "next"
            self.assertEqual(self.main_batch("B4", "0.274688")["reason"], "insufficient_global_reservation")
            self.assertEqual(self.main_batch()["reason"], "duplicate_slot")
            self.assertEqual(len(self.calls), 9)
        journal = self.root / "ledger/main16-slots.jsonl"
        journal.write_bytes(b"".join(journal.read_bytes().splitlines(True)[:-1]))
        self.assertEqual(self.main_batch("B4")["reason"], "dangling_claim")
        self.assertEqual(len(self.calls), 9)

    def test_last_material_failure_precedes_first_claim(self):
        panel = self.panel()
        def missing(root, profile):
            raise FileNotFoundError
        panel[-1] = replace(panel[-1], bundle=missing)
        with patch("agent.evaluation.r8_runner.load_panel", return_value=panel):
            self.assertEqual(self.main_batch()["status"], "NOT_STARTED")
        self.assertFalse(self.calls)
        self.assertEqual((self.root / "ledger/main16-slots.jsonl").read_bytes(), b"")

    def test_b4_specialized_runners_seal_under_isolated_model_limits(self):
        from agent.evaluation.r8_controls import BATCHES
        from agent.evaluation.r8_inputs import Materials, Work, ARCHIVE_SHA, SPECIAL_ROWS
        from agent.evaluation.native_sympy14308_materials import RUNTIME_IMAGE, Sympy14308Materials
        from agent.evaluation.native_xarray4493 import profile
        from agent.evaluation.native_xarray4493.archive import MaterialArchive
        from agent.evaluation.repository_observer import tree_fingerprint
        from tests.evaluation.test_native_flask5063 import _synthetic_flask_task
        from tests.evaluation.test_native_sympy14308 import _synthetic_sympy_task

        django, flask, sympy, xarray = BATCHES["B4"]
        self.assertEqual([p.lease_limit_seconds for p, _ in BATCHES["B4"]], [1800, 600, 600, 1800])
        self.assertEqual(sympy[0].image, BATCHES["B3"][2][0].image)
        panel = self.panel([django])

        def pin(module, name, value):
            self.enterContext(patch("agent.evaluation." + module + "." + name, value))

        for (pins, commit), (task, test_patch), prefix in (
            (flask, _synthetic_flask_task(), "src/flask"),
            (sympy, _synthetic_sympy_task(), "sympy"),
            (xarray, _synthetic_task_and_logs("xarray4094")[:2], "xarray"),
        ):
            task = replace(task, instance_id=pins.task_id, base_commit=commit, row_sha256=SPECIAL_ROWS[pins])
            def bundle(root, native, task=task, test_patch=test_patch, prefix=prefix):
                path = root / "baseline"
                _make_package_repo(path, prefix)
                tree = tree_fingerprint(path)
                spec = profile.sha(profile.encoded(asdict(task)))
                if prefix == "src/flask":
                    pin("native_flask5063.candidate", "SPEC_SHA256", spec)
                    pin("native_flask5063_runner", "MODEL_TREE_SHA256", tree)
                    pin("native_flask5063_runner", "TEST_PATCH_SHA256", sha256(test_patch).hexdigest())
                    return Materials(path)
                if prefix == "sympy":
                    pin("native_sympy14308_runner", "MODEL_TREE_SHA256", tree)
                    return Materials(path, sympy=Sympy14308Materials(
                        RUNTIME_IMAGE, "3.6.13", task, tree, b"source", b"wheel", test_patch))
                pin("native_xarray4493.profile", "SPEC", spec)
                pin("native_xarray4493.profile", "BASELINE", tree)
                pin("native_xarray4493.profile", "TEST_PATCH", profile.sha(test_patch))
                pin("native_xarray4493.profile", "MATERIAL_MANIFEST", profile.sha(b"manifest"))
                archive = MaterialArchive(root / "archive", ARCHIVE_SHA, 1, profile.MATERIAL_MANIFEST)
                return Materials(path, archive=archive, manifest=b"manifest", materials_root=root / "materials")
            panel.append(Work(task, "Inspect solve.", test_patch, bundle))

        self.replies = iter([("ResearchStep", {"reasoning":"inspect", "hypothesis":"test"})] * 4)
        with patch("agent.evaluation.r8_runner.load_panel", return_value=panel), patch(
                "agent.evaluation.trial_spend.MAX_REQUESTS", 1):
            report = self.main_batch("B4")
        self.assertEqual((report["status"], report["api_requests"]), ("COMPLETED", 4), report)
        self.assertTrue(report["owner_sealed"])
        for i, receipt in enumerate(report["trials"], 1):
            self.assertEqual(receipt["cleanup_status"], "CLEANED")
            self.assertTrue(receipt["owner_sealed"])
            self.assertEqual(receipt["api_requests"], 1)
            self.assertEqual(receipt["settled_microcny"], 260)
            self.assertFalse(receipt["resolved"])
            self.assertEqual(json.loads((self.out / f"trial-{i}.json").read_bytes()),
                             json.loads(json.dumps(receipt)))
        self.assertEqual([row["p2p_count"] for row in report["trials"]][1:3], [55, 113])

    def test_xarray4094_binds_pandas_and_support_before_resolving(self):
        from agent.evaluation import native_xarray4094
        from agent.evaluation.r8_controls import BATCHES
        from agent.evaluation.r8_inputs import build_materials
        from agent.evaluation.repository_observer import tree_fingerprint
        panel = self.panel(BATCHES["B3"])
        pandas = self.root / "pandas"
        pandas.mkdir()
        (pandas / "version").write_bytes(b"1.4.4")

        def recipe(task_id, task, image, cache, root):
            _make_package_repo(root / "baseline", "xarray")
            return root / "baseline", {"observer.py": b"fixture"}, pandas

        def bundle(root, profile):
            return build_materials(root, profile, build=recipe, task=panel[0].task, image={},
                                   cache=self.root, patch=panel[0].test_patch, pins=profile.pins)

        def observe(prepared, lease, **kwargs):
            self.assertEqual(kwargs["pandas_root"], pandas)
            self.assertEqual((prepared.inputs / "observer.py").read_bytes(), b"fixture")
            return dict(self.observe(prepared, lease, **kwargs),
                        pandas144_tree_sha256=native_xarray4094.TREE_SHA256)

        panel[0] = replace(panel[0], bundle=bundle)
        self.replies = iter([
            ("ResearchStep", {"reasoning":"inspect", "hypothesis":"check solve"}),
            ("ResearchEvaluation", {"reasoning":"ok", "is_valid":True}), "update solve",
            json.dumps({"tasks":[{"file_path":"xarray/core.py", "logical_task":"solve",
                                  "atomic_tasks":[{"atomic_task":"update solve"}]}]}),
            "review", "<<<<<<< SEARCH\n    return 1\n=======\n    return 3\n>>>>>>> REPLACE",
        ])
        with patch("agent.evaluation.r8_runner.load_panel", return_value=panel), patch(
                "agent.evaluation.native_nontls_container.observe", observe):
            self.assertEqual(self.main_batch("B3")["status"], "NOT_STARTED")
            self.assertFalse(self.calls)
            self.out = self.root / "valid"
            with patch.object(native_xarray4094, "TREE_SHA256", tree_fingerprint(pandas)):
                report = self.main_batch("B3", "0.114688")
        self.assertEqual((report["started"], report["resolved"]), (1, 1), report["trials"][0])
        self.assertEqual(report["stop_reason"], "budget_exhausted")

    def test_global_cap_at_worst_case_across_four_batches(self):
        from agent.evaluation.r8_controls import BATCHES
        directory = self.root / "ledger"
        directory.mkdir()
        journal = directory / "main16-slots.jsonl"
        for i, batch in enumerate(BATCHES):
            self.out = self.root / batch
            if i < 3:
                # Stop after replay, before any task. Inspect admission via the public ledger context.
                from argparse import Namespace
                from agent.evaluation.r8_controls import slot_ledger
                args = Namespace(ledger_dir=directory, batch=batch)
                approval = Namespace(directory=self.out, global_budget=2_400_000, budget=800_000,
                                     revision=AgentCodeRevision("a"*40, AgentRevisionStatus.KNOWN))
                with slot_ledger(args, approval) as ledger:
                    self.assertEqual(ledger.effective, 800_000)
                    for pins, _ in BATCHES[batch]:
                        ledger.append("CLAIMED", pins.task_id)
                        ledger.append("FINISHED", pins.task_id, settled_microcny=200_000,
                                      held_microcny=0, unknown=False, status="finished",
                                      resolved=False, cleanup_status="CLEANED")
            else:
                self.assertEqual(self.main_batch(batch)["reason"], "insufficient_global_reservation")
        self.assertEqual(sum(json.loads(line).get("settled_microcny", 0)
                             for line in journal.read_bytes().splitlines()), 2_400_000)
        self.assertFalse(self.calls)
