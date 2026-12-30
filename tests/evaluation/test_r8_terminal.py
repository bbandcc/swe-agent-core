"""Fault injection at the native boundary, using real SQLite and synthetic HTTP."""
from contextlib import closing, contextmanager
from dataclasses import replace
from itertools import chain, islice
import json
import sqlite3
from unittest.mock import patch

import httpx

from agent.evaluation import native_nontls_lease as ownership
from agent.evaluation.native_generic_runner import GenericNoTlsNativeRunner
from agent.evaluation import r8_native
from agent.runtime.durable import DurableRunStatus
from agent.runtime.checkpointing import checkpoint_serializer
from agent.verification.evaluation import AcceptanceReason, AcceptanceResult
from tests.evaluation.test_r8_runner import R8Fixture


@contextmanager
def latest_checkpoint(runtime, thread_id):
    serde = checkpoint_serializer()
    with closing(sqlite3.connect(runtime / "checkpoints.sqlite")) as db:
        rowid, kind, data = db.execute(
            "SELECT rowid,type,checkpoint FROM checkpoints WHERE thread_id=? AND checkpoint_ns='' "
            "ORDER BY checkpoint_id DESC LIMIT 1", (thread_id,)).fetchone()
        checkpoint = serde.loads_typed((kind, data))
        yield checkpoint
        db.execute("UPDATE checkpoints SET type=?,checkpoint=? WHERE rowid=?",
                   (*serde.dumps_typed(checkpoint), rowid))
        db.commit()


class TerminalEvidenceTests(R8Fixture):
    def provider(self, request):
        body = super().provider(request).json()
        if len(self.calls) >= getattr(self, "truncate_from", 1):
            body["choices"][0]["finish_reason"] = "length"
        return httpx.Response(200, json=body)

    def assert_blocked(self):
        self.replies = iter([("ResearchStep", {"reasoning": "inspect", "hypothesis": "read"})] * 2)
        result = self.invoke("C6", "0.131332")
        row = json.loads((self.out / "trial-1.json").read_bytes())
        self.assertEqual(row["reason"], "model_output_truncated")
        self.assertEqual((result["started"], row["cleanup"], row["seal"]), (1, "UNKNOWN", ""))
        self.assertFalse(row["resolved"])
        self.assertTrue(row["audit_issues"])
        self.assertEqual(result["stop_reason"], "cleanup_unsealed")
        self.assertEqual(result["held_microcny"], 0)
        return row

    def test_replaced_terminal_token(self):
        finalize = GenericNoTlsNativeRunner.finalize_resources

        def replace_token(runner):
            proof = finalize(runner)
            runner._lease["_terminal_seal_token"] = object()
            return proof

        with patch.object(GenericNoTlsNativeRunner, "finalize_resources", replace_token):
            self.assert_blocked()

    def test_journal_drift_after_recovery(self):
        recover = ownership.recover
        for fault in ("missing", "owner", "deadline"):
            self.out = self.root / fault
            self.calls = []

            def change_after_recovery(directory, **kwargs):
                report = recover(directory, **kwargs)
                if report["status"] == "CLEANED":
                    path = directory / "lease.json"
                    lease = json.loads(path.read_bytes())
                    if fault == "missing":
                        lease.pop("terminal_seal", None)
                    elif fault == "owner":
                        lease["owner"] = lease["terminal_seal"]["owner"] = "b" * 32
                    else:
                        lease["deadline"] -= 1
                    path.write_text(json.dumps(lease))
                return report

            with self.subTest(fault=fault), patch.object(ownership, "recover", change_after_recovery):
                self.assert_blocked()

    def test_incomplete_binding_recovery_cannot_rely_on_cleaned_status(self):
        recover = ownership.recover

        def incomplete_report(directory, **kwargs):
            report = recover(directory, **kwargs)
            if report["status"] == "CLEANED" and not kwargs.get("expected_terminal_seal"):
                report["cleanup_complete"] = False
            return report

        with patch.object(ownership, "recover", incomplete_report):
            self.assert_blocked()

    def test_durable_evidence_must_match_original_request(self):
        start = r8_native.start_run
        for fault in ("run_identity", "run_config_digest", "budget", "record", "record_usage",
                      "revision", "paused", "developer_status", "outcome", "runtime_error_code"):
            self.out = self.root / fault
            self.calls = []

            def change(config, request, *args, **kwargs):
                result = start(config, request, *args, **kwargs)
                path = config.runtime_root / result.record_ref
                if fault == "paused":
                    return replace(result, status=DurableRunStatus.PAUSED)
                if fault == "record":
                    path.unlink()
                elif fault == "revision":
                    record = json.loads(path.read_bytes())
                    record["agent_revision"]["commit_sha"] = "c" * 40
                    path.write_text(json.dumps(record))
                elif fault == "record_usage":
                    record = json.loads(path.read_bytes())
                    record["budget"]["usage"][0]["input_tokens"] += 1
                    path.write_text(json.dumps(record))
                else:
                    with latest_checkpoint(config.runtime_root, request.identity.thread_id) as checkpoint:
                        values = checkpoint["channel_values"]
                        if fault == "budget":
                            del values[fault]
                        elif fault in ("outcome", "runtime_error_code"):
                            values[fault] = values[fault].value
                        elif fault == "developer_status":
                            del values[fault]
                        elif fault == "run_identity":
                            values[fault] = replace(request.identity, run_id="foreign")
                        else:
                            values[fault] = "b" * 64
                return result

            with self.subTest(fault=fault), patch.object(r8_native, "start_run", change):
                self.assert_blocked()

    def test_missing_receipt_audit_stops(self):
        with patch.object(GenericNoTlsNativeRunner, "bind_attempts", return_value=None):
            self.assert_blocked()

    def test_conflicting_receipt_audit_stops(self):
        from agent.evaluation.native_receipts import NativeReceiptAudit

        conflict = NativeReceiptAudit(False, ("original_native_identity_mismatch",))
        with patch.object(GenericNoTlsNativeRunner, "bind_attempts", return_value=conflict):
            self.assert_blocked()

    def test_valid_single_baseline_binding_permits_next_trial(self):
        self.truncate_from = 6
        self.replies = chain(islice(self.panel_replies(), 6), self.panel_replies())
        report = self.invoke("C6", "0.132632")
        first = report["trials"][0]
        self.assertEqual(first["reason"], "model_output_truncated")
        self.assertEqual(first["audit_issues"], ("graph_outcome_not_accepted",))
        self.assertEqual((first["cleanup"], first["seal"]), ("CLEANED", "owner_sealed"))
        self.assertEqual((report["started"], report["api_requests"], report["resolved"]), (2, 7, 0))
        self.assertEqual(report["stop_reason"], "budget_exhausted")

    def test_one_observation_still_requires_matching_receipt(self):
        bind = GenericNoTlsNativeRunner.bind_attempts
        self.replies = self.panel_replies()
        self.truncate_from = 6

        def change(runner, result, **kwargs):
            runner._receipts[0]["result_digest"] = "f" * 64
            return bind(runner, result, **kwargs)

        with patch.object(GenericNoTlsNativeRunner, "bind_attempts", change):
            report = self.invoke("C6", "0.131072")
        row = report["trials"][0]
        self.assertEqual(row["reason"], "model_output_truncated")
        self.assertEqual((row["cleanup"], row["seal"]), ("UNKNOWN", ""))
        self.assertEqual(report["stop_reason"], "cleanup_unsealed")

    def test_final_fingerprint_failure_keeps_model_reason(self):
        fingerprint = r8_native.tree_fingerprint

        def fail_generation(path, **kwargs):
            if path.name == "generation":
                raise OSError("sk-fixture")
            return fingerprint(path, **kwargs)

        with patch.object(r8_native, "tree_fingerprint", fail_generation):
            row = self.assert_blocked()
        self.assertIn("native_final_fingerprint_failed", row["audit_issues"])
        self.assertFalse(row["final_sha256"])

    def test_checkpoint_envelope_must_match_latest_root_row(self):
        start = r8_native.start_run
        faults = (
            ("v", 999), ("v", None), ("v", 4.0),
            ("id", "00000000-0000-0000-0000-000000000000"), ("id", None), ("id", 42),
            ("ts", None), ("ts", 42), ("ts", "sk-fixture"),
            ("channel_versions", None), ("channel_versions", []), ("channel_versions", {}),
            ("versions_seen", None), ("versions_seen", []), ("versions_seen", {"node": 1}),
        )
        for index, (field, value) in enumerate(faults):
            self.out = self.root / f"checkpoint-{index}"
            self.calls = []

            def change(config, request, *args, **kwargs):
                result = start(config, request, *args, **kwargs)
                with latest_checkpoint(config.runtime_root, request.identity.thread_id) as checkpoint:
                    if value is None:
                        del checkpoint[field]
                    else:
                        checkpoint[field] = value
                return result

            with self.subTest(field=field, value=value), patch.object(r8_native, "start_run", change):
                row = self.assert_blocked()
                self.assertEqual(row["audit_issues"], ["native_checkpoint_unconfirmed"])
                self.assertEqual([r["conservative_cny"] for r in row["requests"]], ["0.00026"])
                spend = next(self.out.glob("*/spend/trial.jsonl"))
                events = [json.loads(line) for line in spend.read_bytes().splitlines()]
                self.assertEqual([e["event"] for e in events], ["POLICY", "RESERVED", "SETTLED"])
                self.assertEqual(events[-1]["microcny"], 260)

    def test_corrupt_latest_row_after_recovery_cannot_fall_back_to_valid_predecessor(self):
        recover = ownership.recover

        def duplicate_under_another_id(directory, **kwargs):
            report = recover(directory, **kwargs)
            if kwargs.get("expected_terminal_seal"):
                runtime = directory.parent / "runtime"
                record = json.loads(next((runtime / "records").glob("*.json")).read_bytes())
                with closing(sqlite3.connect(runtime / "checkpoints.sqlite")) as db:
                    db.execute(
                        "INSERT INTO checkpoints (thread_id,checkpoint_ns,checkpoint_id,parent_checkpoint_id,"
                        "type,checkpoint,metadata) SELECT thread_id,checkpoint_ns,?,checkpoint_id,type,checkpoint,"
                        "metadata FROM checkpoints WHERE thread_id=? AND checkpoint_ns='' "
                        "ORDER BY checkpoint_id DESC LIMIT 1",
                        ("ffffffff-ffff-6fff-8fff-ffffffffffff", record["identity"]["thread_id"]))
                    db.commit()
            return report

        with patch.object(ownership, "recover", duplicate_under_another_id):
            row = self.assert_blocked()
        self.assertEqual(row["audit_issues"], ["native_checkpoint_unconfirmed"])

    def run_panel(self, *, pass_post=True, truncate_from=99):
        self.truncate_from = truncate_from
        self.replies = self.panel_replies(direct=pass_post)
        return self.invoke("C6", "0.140000")

    def test_clean_success_with_acceptance_can_continue(self):
        report = self.run_panel()
        self.assertEqual((report["started"], report["resolved"], report["api_requests"]), (4, 4, 24))
        self.assertEqual((report["held_microcny"], report["conservative_cny"]), (0, "0.00624"))

    def test_clean_rejection_can_continue_without_credit(self):
        self.truncate_from = 7
        self.replies = chain(islice(self.panel_replies(), 6), self.panel_replies())
        report = self.invoke("C6", "0.132632")
        first = report["trials"][0]
        self.assertFalse(first["accepted"])
        self.assertEqual(first["audit_issues"], ("graph_outcome_not_accepted",))
        self.assertEqual((first["cleanup"], first["seal"]), ("CLEANED", "owner_sealed"))
        self.assertEqual((report["started"], report["resolved"], report["api_requests"]), (2, 0, 7))
        self.assertEqual(report["stop_reason"], "budget_exhausted")

    def test_missing_checkpoint_timestamp_invalidates_an_accepted_trial(self):
        start = r8_native.start_run

        def change(config, request, *args, **kwargs):
            result = start(config, request, *args, **kwargs)
            with latest_checkpoint(config.runtime_root, request.identity.thread_id) as checkpoint:
                del checkpoint["ts"]
            return result

        with patch.object(r8_native, "start_run", change):
            report = self.run_panel()
        row = report["trials"][0]
        self.assertTrue(row["graph_completed"])
        self.assertEqual((row["cleanup"], row["seal"], row["accepted"], row["audited"]),
                         ("UNKNOWN", "", False, False))
        self.assertEqual((report["started"], report["resolved"], report["stop_reason"]),
                         (1, 0, "cleanup_unsealed"))
        self.assertEqual((report["api_requests"], report["conservative_cny"], report["held_microcny"]),
                         (6, "0.00156", 0))

    def test_matching_but_false_rejection_cannot_override_verification(self):
        start = r8_native.start_run
        rejection = AcceptanceResult(False, AcceptanceReason.TARGET_NOT_PASSED)

        def change(config, request, *args, **kwargs):
            result = start(config, request, *args, **kwargs)
            with latest_checkpoint(config.runtime_root, request.identity.thread_id) as checkpoint:
                checkpoint["channel_values"]["acceptance"] = rejection
            return replace(result, state={**result.state, "acceptance": rejection})

        with patch.object(r8_native, "start_run", change):
            report = self.run_panel()
        self.assertEqual((report["started"], report["resolved"], report["stop_reason"]), (1, 0, "cleanup_unsealed"))
        self.assertIn("native_record_mismatch", report["trials"][0]["audit_issues"])

    def test_persisted_acceptance_and_terminal_channels_are_required(self):
        recover = ownership.recover
        accepted = AcceptanceResult(True, AcceptanceReason.ACCEPTED)
        rejected = AcceptanceResult(False, AcceptanceReason.TARGET_NOT_PASSED)
        missing = object()
        for name, original, replacement in (
            ("reject", accepted, rejected),
            ("delete", accepted, missing),
            ("null", accepted, None),
            ("reason", accepted, AcceptanceResult(True, AcceptanceReason.TARGET_NOT_PASSED)),
            ("type", accepted, dict(accepted=True, reason="accepted")),
            ("reverse", rejected, accepted),
            ("unexpected", missing, accepted),
            ("extra_null", missing, None),
            ("missing_null", None, missing),
        ):
            self.out = self.root / name
            self.calls = []
            observed = []

            def change(directory, **kwargs):
                report = recover(directory, **kwargs)
                if kwargs.get("expected_terminal_seal") and not observed:
                    runtime = directory.parent / "runtime"
                    record = json.loads(next((runtime / "records").glob("*.json")).read_bytes())
                    with latest_checkpoint(runtime, record["identity"]["thread_id"]) as cp:
                        values = cp["channel_values"]
                        observed.append(values.get("acceptance", missing))
                        if replacement is missing:
                            del values["acceptance"]
                        else:
                            values["acceptance"] = replacement
                return report

            with self.subTest(fault=name), patch.object(ownership, "recover", change):
                truncate = 1 if original is missing else 6 if original is None else 99
                report = self.run_panel(pass_post=original != rejected, truncate_from=truncate)
                self.assertEqual(observed, [original])
                row = report["trials"][0]
                self.assertEqual((report["started"], report["resolved"], report["stop_reason"]),
                                 (1, 0, "cleanup_unsealed"))
                self.assertEqual((row["cleanup"], row["seal"], row["accepted"], row["audited"]),
                                 ("UNKNOWN", "", False, False))
                self.assertIn("native_checkpoint_unconfirmed", row["audit_issues"])
                self.assertEqual(row["reason"], "model_output_truncated" if truncate < 99 else "completed")
                count = min(truncate, 6)
                self.assertEqual((report["api_requests"], report["held_microcny"]), (count, 0))
                self.assertEqual(report["conservative_cny"], "0.00026" if count == 1 else "0.00156")

    def _record_clean_container(self, lease, pins, index):
        """Record one container in the lease and cleanly mark it removed like real Docker."""
        name = f"{pins.name_prefix}{index:032x}"
        cid = f"{index:064x}"
        image_id = "sha256:" + ("a" * 64)
        inputs = ownership.ordinary(lease["directory"], pins=pins) / f"case-{index}"
        inputs.mkdir(exist_ok=True)
        ownership.begin_container(lease, name, inputs, image_id, pins=pins)
        ownership.confirm_container(lease, name, {
            "Id": cid,
            "Name": "/" + name,
            "Image": image_id,
            "Created": "2026-12-30T07:38:59.975220225Z",
            "Config": {
                "Image": pins.image,
                "Labels": {"org.opencontainers.image.version": "22.04", pins.label: lease["owner"]},
            },
        }, pins=pins)
        lease["containers"][-1]["removed"] = True
        ownership.save_lease(lease, pins=pins)

    def test_post_freeze_failure_before_container_creation_seals_cleanly_without_halting_cohort(self):
        from agent.evaluation.repository_candidate import CandidateSnapshotResult, freeze_candidate

        freeze_calls = {"count": 0}
        container_seq = {"n": 0}

        def observe_with_container(prepared, lease, *, pins, **kwargs):
            # Record real-style baseline container in lease; post never reaches observe.
            container_seq["n"] += 1
            self._record_clean_container(lease, pins, container_seq["n"])
            from agent.evaluation.native_generic_candidate import validate_guest
            from tests.evaluation.test_native_r6_profiles import _synthetic_task_and_logs
            _, _, before, after = _synthetic_task_and_logs(pins.key)
            edits = json.loads((prepared.inputs / "candidate.json").read_bytes())
            passed = any("return 3" in p.read_text() for p in (prepared.directory / "sealed").rglob("core.py"))
            payload = dict(phase="completed", candidate_import_verified=True, cleanup_children=True,
                           source_unchanged=True, candidate_sha256=prepared.candidate_sha256,
                           environment_sha256=prepared.environment_sha256, exit_code=0 if passed else 1,
                           native_log=after if passed else before, native_stderr="",
                           edits={e["path"]: e["after"] for e in edits})
            validate_guest(prepared, payload, execution_deadline=kwargs["execution_deadline"])
            (prepared.directory / "guest-result.json").write_text(json.dumps(payload))
            return dict(status="OBSERVED", cleanup_complete=True, creation_unknown=False, gate_released=True)

        def fail_first_trial_post_freeze(baseline, generation, policy, destination, **kwargs):
            freeze_calls["count"] += 1
            # Call 1 is trial 1 baseline; call 2 is trial 1 post (before container creation).
            if freeze_calls["count"] == 2:
                return CandidateSnapshotResult(False, error_code="rename_io_error:winerror=5")
            return freeze_candidate(baseline, generation, policy, destination, **kwargs)

        self.truncate_from = 99
        self.replies = self.panel_replies(direct=True)
        with (
            patch("agent.evaluation.native_nontls_container.observe", observe_with_container),
            patch("agent.evaluation.native_generic_runner.freeze_candidate", fail_first_trial_post_freeze),
        ):
            report = self.invoke("C0", "0.80")
        first = report["trials"][0]
        self.assertEqual(first["state"], "finished")
        self.assertFalse(first["accepted"])
        self.assertFalse(first["resolved"])
        self.assertFalse(first["audited"])
        self.assertFalse(first["graph_completed"])
        self.assertEqual(first["infra_error"], "native_verification_error")
        self.assertEqual((first["cleanup"], first["seal"]), ("CLEANED", "owner_sealed"))
        self.assertEqual(first["audit_issues"], ("uncreated_terminal_verification_error",))
        self.assertEqual(first["checked_sha256"], "")
        # Cohort did NOT falsely halt with cleanup_unsealed; remaining 3 trials completed and resolved.
        self.assertIsNone(report["stop_reason"])
        self.assertEqual((report["started"], report["finished"], report["resolved"]), (4, 4, 3))

    def test_baseline_freeze_failure_with_empty_sealed_containers_seals_cleanly(self):
        from agent.evaluation.repository_candidate import CandidateSnapshotResult, freeze_candidate

        freeze_calls = {"count": 0}

        def fail_first_trial_baseline_freeze(baseline, generation, policy, destination, **kwargs):
            freeze_calls["count"] += 1
            if freeze_calls["count"] == 1:
                return CandidateSnapshotResult(False, error_code="rename_io_error:winerror=32")
            return freeze_candidate(baseline, generation, policy, destination, **kwargs)

        self.truncate_from = 99
        self.replies = chain(
            [
                ("ResearchStep", {"reasoning": "inspect", "hypothesis": "check solve"}),
                ("ResearchEvaluation", {"reasoning": "yes", "is_valid": True}),
                "update solve",
                json.dumps({"tasks": [{"file_path": "sphinx/core.py", "logical_task": "solve",
                                       "atomic_tasks": [{"atomic_task": "update solve"}]}]}),
            ],
            islice(self.panel_replies(direct=True), 6, None),
        )
        with patch("agent.evaluation.native_generic_runner.freeze_candidate", fail_first_trial_baseline_freeze):
            report = self.invoke("C0", "0.80")
        first = report["trials"][0]
        self.assertFalse(first["accepted"])
        self.assertFalse(first["resolved"])
        self.assertEqual(first["infra_error"], "native_verification_error")
        self.assertEqual((first["cleanup"], first["seal"]), ("CLEANED", "owner_sealed"))
        self.assertEqual(first["audit_issues"], ("uncreated_terminal_verification_error",))
        self.assertIsNone(report["stop_reason"])
        self.assertEqual((report["started"], report["finished"], report["resolved"]), (4, 4, 3))

    def test_created_container_without_receipt_still_reports_native_binding_conflict(self):
        container_seq = {"n": 0}

        def observe_creates_container_then_fails_on_post(prepared, lease, *, pins, **kwargs):
            container_seq["n"] += 1
            self._record_clean_container(lease, pins, container_seq["n"])
            edits = json.loads((prepared.inputs / "candidate.json").read_bytes())
            if edits:
                # Container #2 WAS created in lease, but observation failed without issuing a receipt!
                return dict(status="ERROR", cleanup_complete=True, creation_unknown=False, gate_released=False)
            from agent.evaluation.native_generic_candidate import validate_guest
            from tests.evaluation.test_native_r6_profiles import _synthetic_task_and_logs
            _, _, before, _ = _synthetic_task_and_logs(pins.key)
            payload = dict(phase="completed", candidate_import_verified=True, cleanup_children=True,
                           source_unchanged=True, candidate_sha256=prepared.candidate_sha256,
                           environment_sha256=prepared.environment_sha256, exit_code=1,
                           native_log=before, native_stderr="", edits={})
            validate_guest(prepared, payload, execution_deadline=kwargs["execution_deadline"])
            (prepared.directory / "guest-result.json").write_text(json.dumps(payload))
            return dict(status="OBSERVED", cleanup_complete=True, creation_unknown=False, gate_released=True)

        self.truncate_from = 99
        self.replies = self.panel_replies(direct=True)
        with patch("agent.evaluation.native_nontls_container.observe", observe_creates_container_then_fails_on_post):
            report = self.invoke("C0", "0.80")
        first = report["trials"][0]
        self.assertFalse(first["accepted"])
        self.assertFalse(first["resolved"])
        self.assertEqual((first["cleanup"], first["seal"]), ("UNKNOWN", ""))
        self.assertEqual(first["audit_issues"], ("native_binding_conflict",))
        self.assertEqual((report["started"], report["stop_reason"]), (1, "cleanup_unsealed"))

    def test_unsealed_or_in_flight_lease_on_pre_container_failure_still_halts(self):
        from agent.evaluation.repository_candidate import CandidateSnapshotResult, freeze_candidate

        for fault in ("unsealed", "creation_unknown", "residual_container"):
            with self.subTest(fault=fault):
                self.out = self.root / f"pre-container-{fault}"
                self.calls = []
                freeze_calls = {"count": 0}

                def fail_baseline_freeze(baseline, generation, policy, destination, **kwargs):
                    freeze_calls["count"] += 1
                    if freeze_calls["count"] == 1:
                        return CandidateSnapshotResult(False, error_code="rename_io_error:winerror=5")
                    return freeze_candidate(baseline, generation, policy, destination, **kwargs)

                save = ownership.save_lease

                def tamper_lease(lease, *, pins):
                    journal = dict(lease)
                    if "terminal_seal" in journal:
                        if fault == "unsealed":
                            journal.pop("terminal_seal", None)
                        elif fault == "creation_unknown":
                            journal["creation_unknown"] = True
                        elif fault == "residual_container":
                            journal["containers"] = [{
                                "name": f"{pins.name_prefix}{'1'*32}",
                                "id": "1" * 64,
                                "created_at": "2026-12-30T07:38:59Z",
                                "image_id": "sha256:" + ("a" * 64),
                                "inputs": lease["directory"],
                                "removed": False,
                            }]
                    save(journal, pins=pins)

                self.truncate_from = 99
                self.replies = self.panel_replies(direct=True)
                with (
                    patch("agent.evaluation.native_generic_runner.freeze_candidate", fail_baseline_freeze),
                    patch.object(ownership, "save_lease", tamper_lease),
                ):
                    report = self.invoke("C0", "0.80")
                first = report["trials"][0]
                self.assertEqual((first["cleanup"], first["seal"]), ("UNKNOWN", ""))
                self.assertFalse(first["resolved"])
                self.assertEqual((report["started"], report["stop_reason"]), (1, "cleanup_unsealed"))
