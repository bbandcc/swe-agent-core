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

    def test_only_bound_post_case_rejections_interrupt_the_infra_streak(self):
        from agent.evaluation.r8_metrics import native_infra_error
        from agent.evaluation.native_result import validate_native_attempt
        from agent.verification import VerificationStatus
        from tests.evaluation.test_native_result import NativeResultTests

        data = NativeResultTests()
        data.setUp()
        def attempt(identity, log, completed=True):
            return validate_native_attempt(data.spec, identity, expected_identity=identity,
                log=log, exit_code=1, completed=completed, cleanup_complete=True)
        baseline = attempt(data.before, "FAILED f2p\nPASSED p2p")
        rows = []
        for name, log in (("a", "PASSED p2p"), ("b", "ERROR f2p\nPASSED p2p")):
            post = attempt(data.after, log)
            infra = native_infra_error(VerificationStatus.VERIFICATION_ERROR, (baseline, post))
            self.assertEqual(infra, "")
            rows.append(replace(self.ok, task=name, accepted=False, audited=False, infra_error=infra))
        self.assertIsNone(summarize(rows)["stop_reason"])
        self.assertEqual(summarize(rows)["resolved"], 0)
        for observations in ((), (baseline,), (baseline, attempt(data.after, "", False)),
                             (baseline, attempt(data.after, "FAILED f2p\nPASSED p2p"))):
            infra = native_infra_error(VerificationStatus.VERIFICATION_ERROR, observations)
            self.assertEqual(infra, "native_verification_error")
            self.assertEqual(summarize([replace(r, infra_error=infra) for r in rows])["stop_reason"],
                             "repeated_infrastructure_failure")

    def test_missing_edit_finish_reason_stays_unknown(self):
        row = replace(self.ok, requests=(
            Request(20, 3, Decimal("0.01"), "research", "stop"),
            Request(40, 5, Decimal("0.02"), "edit"),
        ))
        report = summarize([row])
        self.assertEqual(report["stage_usage"]["research"]["finish_reasons"], {"stop": 1})
        self.assertEqual(report["stage_usage"]["edit"]["finish_reasons"], {})
        self.assertIsNone(report["trials"][0]["requests"][-1]["finish_reason"])

    def test_uncollected_edit_breakdown_stays_unknown(self):
        unknown = replace(self.ok, edits=("rejected",))
        empty = replace(self.ok, task="b", edits=(), edit_breakdown={})
        self.assertEqual(summarize([empty])["edit_breakdown"]["match_rejected"], 0)
        report = summarize([unknown, empty])
        self.assertIsNone(report["edit_breakdown"])
        self.assertIsNone(report["trials"][0]["edit_breakdown"])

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

    def test_c11_explicit_two_round_compact_arm(self):
        baseline = self.run_cli("--dry-run")
        self.assertEqual(baseline["arm"], "C0")
        report = self.run_cli("--fake-model", "--arm", "C11")
        self.assertEqual(report["policy"], dict(baseline["policy"], research_round_limit=2,
                         compact_exchanges=True, thinking_mode="disabled", max_output_tokens=2048))
        self.assertEqual(report["observed_rounds"], [2, 2])
        self.assertEqual(self.run_cli("--real", "--arm", "C11", "--cohort", "main16",
                                      "--batch", "B1")["reason"], "invalid_main_batch")

    def test_c6_isolated_thinking_policy(self):
        plans = [self.run_cli("--dry-run", "--arm", f"C{i}") for i in range(6)]
        report = self.run_cli("--fake-model", "--arm", "C6")
        self.assertEqual(report["policy"], dict(plans[0]["policy"], thinking_mode="enabled",
                                                max_output_tokens=4096))
        self.assertEqual(report["edits"], {"first": 1, "rejected": 1})
        for plan in plans:
            self.assertNotIn("thinking_mode", plan["policy"])
            self.assertNotIn("max_output_tokens", plan["policy"])
            self.assertNotEqual(report["semantic_config_digest"], plan["semantic_config_digest"])

    def test_format_arm_has_separate_identity(self):
        base = self.run_cli("--dry-run")
        retry = self.run_cli("--dry-run", "--arm", "C5")
        self.assertNotEqual(base["semantic_config_digest"], retry["semantic_config_digest"])
        self.assertEqual(retry["policy"]["local_retry_limit"], 0)

    def test_fake_format_arm_reports_policy_and_match_rejection(self):
        base, retry = (self.run_cli("--fake-model", "--arm", arm) for arm in ("C0", "C5"))
        self.assertNotIn("format_retry_limit", base["policy"])
        self.assertEqual(retry["policy"], {**base["policy"], "format_retry_limit": 1})
        for report in (base, retry):
            self.assertEqual(report["edits"], {"first": 1, "rejected": 1})
            self.assertEqual(report["edit_breakdown"], {
                "noop": 0, "invalid_model_response": 0, "match_rejected": 1,
                "other_rejected": 0, "match_not_found": 1,
            })
            rejected, applied = report["trials"]
            self.assertEqual(rejected["edits"], ("rejected",))
            self.assertEqual(rejected["edit_breakdown"], {"match_rejected": 1, "match_not_found": 1})
            self.assertEqual(applied["edits"], ("first",))
            self.assertEqual(applied["edit_breakdown"], {})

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


class MainCohortTests(unittest.TestCase):
    def test_frozen_batches(self):
        from agent.evaluation.r8_controls import BATCHES, PANEL
        self.assertEqual(BATCHES["B1"], PANEL)
        self.assertEqual(list(BATCHES), ["B1", "B2", "B3", "B4"])
        ids = [pins.task_id for batch in BATCHES.values() for pins, _ in batch]
        self.assertEqual([task.split("-")[-1] for task in ids],
                         "8435 13142 7228 14995 6938 7975 23913 25079 4094 15252 13496 18835 13768 5063 14308 4493".split())
        self.assertEqual(len(set(ids)), 16)
        self.assertTrue(set(ids).isdisjoint({"psf__requests-3362", "pallets__flask-4045",
                                             "pytest-dev__pytest-9359", "mwaskom__seaborn-3010"}))

    def test_historical_ledger_is_read_only_and_excludes_used_slots(self):
        from unittest.mock import patch
        from hashlib import sha256
        from agent.evaluation import r8_inputs
        from agent.evaluation.r8_controls import BATCHES
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "batch.jsonl"
            raw = b'{"task_id":"psf__requests-3362"}\n'
            path.write_bytes(raw)
            with self.assertRaises(ValueError):
                r8_inputs.check_legacy(path, BATCHES["B1"])
            with patch.object(r8_inputs, "LEDGER_SHA", sha256(raw).hexdigest()):
                r8_inputs.check_legacy(path, BATCHES["B1"])
                from agent.evaluation.native_nontls_profile import FLASK5063
                raw = json.dumps({"task_id": FLASK5063.task_id}).encode()
                path.write_bytes(raw)
                with patch.object(r8_inputs, "LEDGER_SHA", sha256(raw).hexdigest()), self.assertRaises(ValueError):
                    r8_inputs.check_legacy(path, BATCHES["B4"])
                self.assertEqual(path.read_bytes(), raw)

    def test_xarray4493_requires_original_archive_and_manifest(self):
        from unittest.mock import patch
        from agent.evaluation.native_nontls_profile import XARRAY4493
        from agent.evaluation.native_xarray4493 import profile
        from agent.evaluation.native_xarray4493.archive import MaterialArchive
        from agent.evaluation import r8_inputs
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            materials = root / "x4a-e9a64ab917/i"
            materials.mkdir(parents=True)
            (materials / "manifest.json").write_bytes(b"wrong")
            for digest in ("0"*64, r8_inputs.ARCHIVE_SHA):
                archive = MaterialArchive(root / "fixed-materials.tar", digest, 4, profile.MATERIAL_MANIFEST)
                with patch.object(r8_inputs, "validate_materials"), patch.object(
                        r8_inputs, "validate_material_archive", return_value=archive), self.assertRaises(ValueError):
                    r8_inputs.build_materials(root, None, build=None, task=None, image={}, cache=root,
                                              patch=b"wrong", pins=XARRAY4493)
            self.assertFalse((root / "baseline").exists())

    def test_error_baselines_only_for_reviewed_native_cases(self):
        trial = Trial(task="sympy__sympy-18835", digest="a"*64, state="finished", graph_completed=True,
                      accepted=True, audited=True, checked_sha256="b"*64, final_sha256="b"*64,
                      cleanup="CLEANED", seal="owner_sealed", expected_p2p=(),
                      expected_f2p=("test_uniq",), f2p=(Case("test_uniq", "ERROR", "PASSED"),))
        self.assertTrue(trial.resolved())
        self.assertFalse(replace(trial, task="other").resolved())
        self.assertFalse(replace(trial, audited=False).resolved())
        self.assertFalse(replace(trial, expected_f2p=("other",),
                                 f2p=(Case("other", "ERROR", "PASSED"),)).resolved())
