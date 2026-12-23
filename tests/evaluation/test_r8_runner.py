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
        self.assertEqual(report["held_microcny"], 114688)
        self.assertEqual(self.invoke()["reason"], "invalid_cohort")
        self.assertEqual(json.loads((self.out / "summary.json").read_bytes()), json.loads(json.dumps(report)))

    def test_cohort_reserve_stops_before_second_request(self):
        self.replies = iter([("ResearchStep", {"reasoning":"inspect", "hypothesis":"check solve"})])
        report = self.invoke(budget="0.114688")
        self.assertEqual(report["stop_reason"], "budget_exhausted", report)
        self.assertEqual(report["api_requests"], 1)
        self.assertEqual(report["conservative_cny"], "0.00026")

    def test_panel_with_repair_binds_real_receipts(self):
        def replies():
            for pins, _ in PANEL:
                package = REVIEWED_RUNNER_PROFILES[pins.key].candidate_policy.editable_prefixes[0]
                yield ("ResearchStep", {"reasoning":"inspect", "hypothesis":"check solve"})
                yield ("ResearchEvaluation", {"reasoning":"yes", "is_valid":True})
                yield "update solve"
                yield json.dumps({"tasks":[{"file_path": package + "/core.py", "logical_task":"solve",
                                             "atomic_tasks":[{"atomic_task":"update solve"}]}]})
                for old in (1, 2):
                    yield "review"
                    yield f"<<<<<<< SEARCH\n    return {old}\n=======\n    return {old+1}\n>>>>>>> REPLACE"
        from agent.evaluation.r8_controls import PANEL
        from agent.evaluation.native_generic_runner import REVIEWED_RUNNER_PROFILES
        self.replies = replies()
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
        # One request settles at ¥0.089410. A second reservation exceeds ¥0.20.
        self.replies = iter([("ResearchStep", {"reasoning": "inspect", "hypothesis": "check solve"})] * 4)
        self.usage = {"prompt_tokens": 44701, "completion_tokens": 1, "total_tokens": 44702}
        return self.invoke(budget=budget)

    def test_single_trial_cap_independent_of_cohort(self):
        report = self.limited_trials("0.40")
        self.assertIsNone(report["stop_reason"])
        self.assertEqual(report["started"], 4)
        self.assertEqual([len(row["requests"]) for row in report["trials"]], [1, 1, 1, 1])
        self.assertEqual(report["conservative_cny"], "0.35764")

    def test_next_trial_requires_one_full_reservation(self):
        # After task one, ¥0.114688 is enough. One micro-CNY less is not.
        for budget, started in (("0.204098", 2), ("0.204097", 1)):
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
