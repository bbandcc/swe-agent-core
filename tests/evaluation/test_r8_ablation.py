import json
import tempfile
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

from agent.evaluation.r8_metrics import Case, Request, Trial, summarize


class MetricsTests(unittest.TestCase):
    def setUp(self):
        self.ok = Trial(
            task="a", digest="a" * 64, state="finished", graph_completed=True,
            accepted=True, audited=True, checked_sha256="b" * 64, final_sha256="b" * 64,
            cleanup="CLEANED", seal="owner_sealed",
            expected_f2p=("fix",), expected_p2p=("keep",),
            f2p=(Case("fix", "FAILED", "PASSED"),), p2p=(Case("keep", "PASSED", "PASSED"),),
            edits=("first", "corrected"), repairs=2,
            requests=(Request(20, 10, Decimal("0.012")),),
            seconds={"verify": 1.5},
        )

    def test_counts_include_failed_and_unknown_requests_without_inventing_cost(self):
        failed = replace(self.ok, task="b", accepted=False, repairs=1, edits=("retry_failed",),
                         requests=(Request(None, None, None), Request(2, 1, Decimal("0.002"))))
        rows = [self.ok, failed, Trial("c", self.ok.digest, "excluded", reason="unsupported"),
                Trial("d", self.ok.digest, "scheduled")]
        report = summarize(rows)
        self.assertEqual([report[k] for k in ("scheduled", "started", "finished", "excluded",
                                              "resolved", "total")], [4, 2, 2, 1, 1, 3])
        self.assertEqual(report["api_requests"], 3)
        self.assertEqual(report["usage_coverage"], 2 / 3)
        self.assertEqual(report["conservative_cny"], "UNKNOWN")
        self.assertEqual(report["known_cny"], "0.014")
        self.assertEqual(report["first_hit_rate"], 1 / 3)
        self.assertEqual(report["correction_rate"], .5)
        self.assertEqual(report["corrections"], 1)
        self.assertEqual(report["repair_triggered"], 2)
        self.assertEqual(report["repair_attempts"], 3)
        self.assertEqual(report["repair_converted"], 1)
        self.assertEqual(report["phase_seconds"], {"verify": 3.0})
        self.assertEqual(report["trials"][0]["p2p"][0]["post"], "PASSED")
        self.assertEqual(report["trials"][0]["seal"], "owner_sealed")
        json.dumps(report, allow_nan=False)

    def test_resolution_requires_complete_bound_evidence(self):
        for changes in (dict(final_sha256="c" * 64), dict(checked_sha256="", final_sha256=""),
                        dict(f2p=()), dict(p2p=()),
                        dict(f2p=(Case("wrong", "FAILED", "PASSED"),)),
                        dict(p2p=(Case("keep", "PASSED", "ERROR"),)),
                        dict(f2p=(Case("fix", "FAILED", "FAILED"),)),
                        dict(cleanup="UNKNOWN"), dict(seal=""), dict(graph_completed=False),
                        dict(audited=False), dict(accepted=False)):
            with self.subTest(changes=changes):
                self.assertEqual(summarize([replace(self.ok, **changes)])["resolved"], 0)
        for row in (self.ok, replace(self.ok, task="b", digest="c" * 64),
                    replace(self.ok, task="b", repairs=3),
                    replace(self.ok, task="b", state="excluded"),
                    replace(self.ok, task="fixture/b", synthetic=True)):
            with self.assertRaises(ValueError):
                summarize([self.ok, row])

    def test_stop_signals_preserve_attempt_costs(self):
        self.assertEqual(summarize([replace(self.ok, cleanup="UNKNOWN")])["stop_reason"],
                         "cleanup_unsealed")
        self.assertEqual(summarize([replace(self.ok, final_sha256="f" * 64)])["stop_reason"],
                         "invalid_acceptance")
        for issue in ("unauthorized", "secret_leak", "false_acceptance"):
            self.assertEqual(summarize([replace(self.ok, incident=issue)])["stop_reason"], issue)
        first = replace(self.ok, accepted=False, infra_error="fixture_timeout")
        self.assertIsNone(summarize([first])["stop_reason"])
        report = summarize([first, replace(first, task="b")])
        self.assertEqual(report["stop_reason"], "repeated_infrastructure_failure")
        self.assertEqual(report["conservative_cny"], "0.024")

    def test_unknown_is_not_zero_or_negative(self):
        for amount in ("NaN", "-1", "Infinity"):
            with self.assertRaises(ValueError):
                Request(0, 0, Decimal(amount))
        row = replace(self.ok, requests=(Request(None, None, None),))
        self.assertEqual(summarize([row])["conservative_cny"], "UNKNOWN")


class RunnerTests(unittest.TestCase):
    def run_cli(self, *args):
        from scripts.r8_ablation import run
        report = run(list(args))
        self.assertEqual(report["api_requests"], 0)
        json.dumps(report, allow_nan=False)
        return report

    def test_single_variable_matrix_and_stable_default(self):
        plans = [self.run_cli("--dry-run", "--arm", f"C{i}") for i in range(5)]
        self.assertEqual(self.run_cli("--dry-run"), plans[0])
        self.assertEqual(len({p["semantic_config_digest"] for p in plans}), 5)
        self.assertEqual(plans[0]["policy"], dict(last_n_observations=None,
                         research_round_limit=None, local_retry_limit=0, repair_policy="regression_only"))
        for plan, (key, value) in zip(plans[1:], (
            ("last_n_observations", 4), ("research_round_limit", 3),
            ("local_retry_limit", 2), ("repair_policy", "bounded_f2p_feedback"),
        ), strict=True):
            self.assertEqual(plan["policy"], {**plans[0]["policy"], key: value})
            self.assertEqual(plan["status"], "DRY_RUN")
            self.assertEqual(plan["scheduled"], 4)
            self.assertEqual(plan["started"], 0)
            self.assertEqual(len(plan["panel"]), 4)
            for trial in plan["trials"]:
                pin = plan["panel"][trial["task"]]
                self.assertRegex(pin["base_commit"], "^[a-f0-9]{40}$")
                self.assertRegex(pin["image"], "@sha256:[a-f0-9]{64}$")
            self.assertEqual(plan["panel"], plans[0]["panel"])

    def test_incomplete_or_unverified_paid_arguments_never_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            price = root / "snapshot.json"
            price.write_text("{}")
            output = root / "new"
            gates = [("--cohort-dir", str(output)), ("--price-snapshot", str(price)),
                     ("--budget-cny", "1.00"), ("--confirm-real",),
                     ("--env-file", str(price)), ("--ci-receipt", str(price))]
            self.assertEqual(self.run_cli()["status"], "NOT_STARTED")
            for i in range(len(gates) + 1):
                args = [arg for j, pair in enumerate(gates) if i != j for arg in pair]
                denied = self.run_cli("--real", *args)
                self.assertEqual(denied["status"], "NOT_STARTED")
                if i < len(gates):
                    self.assertIn(gates[i][0], denied["missing"])
            self.assertFalse(output.exists())
            for amount in ("0", "-1", "NaN", "Infinity"):
                self.assertEqual(self.run_cli("--real", "--budget-cny", amount)["reason"],
                                 "invalid_budget")
            self.assertEqual(self.run_cli("--real", "--cohort-dir", str(root))["reason"],
                             "invalid_cohort")

    def test_legacy_directory_never_admitted(self):
        for suffix in ("", "/batch.jsonl", "/new", "/../new"):
            path = ".research-cache/native-unhinted20-four-cny-v1" + suffix
            for mode in ("--real", "--fake-model", "--dry-run"):
                self.assertEqual(self.run_cli(mode, "--cohort-dir", path)["reason"], "legacy_ledger")
                self.assertEqual(self.run_cli(mode, "--price-snapshot", path)["reason"], "legacy_ledger")

    def test_fake_graph_proves_retry_and_repair_without_touching_native_slots(self):
        for i in range(5):
            with self.subTest(arm=i):
                result = self.run_cli("--fake-model", "--arm", f"C{i}")
                self.assertTrue(result["synthetic"])
                self.assertEqual(result["status"], "FAKE_MODEL")
                self.assertEqual(result["semantic_config_digest"],
                                 self.run_cli("--dry-run", "--arm", f"C{i}")["semantic_config_digest"])
                self.assertEqual(result["finished"], 2)
                self.assertEqual(result["observed_rounds"], [3, 3] if i == 2 else [1, 1])
                self.assertEqual(result["masked_observations"], [1, 1] if i == 1 else [0, 0])
                self.assertEqual(result["trials"][0]["f2p"][0]["post"],
                                 "PASSED" if i == 3 else "FAILED")
                self.assertEqual(result["resolved"], int(i in (3, 4)))
                self.assertEqual(result["corrections"], int(i == 3))
                self.assertEqual(result["repair_converted"], int(i == 4))
                self.assertEqual(result["conservative_cny"], "0")
                self.assertIsNone(result["usage_coverage"])
                for trial in result["trials"]:
                    self.assertEqual(trial["seal"], "fixture_removed")
                    self.assertTrue(trial["task"].startswith("fixture/"))
                    self.assertEqual(trial["cleanup"], "CLEANED")
                    self.assertEqual(trial["p2p"][0]["post"], "PASSED")
