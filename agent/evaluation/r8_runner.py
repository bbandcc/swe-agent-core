"""One fresh, non-resumable R8 arm. The provider is reachable only after admission."""

from contextlib import contextmanager, ExitStack
from dataclasses import replace
from decimal import Decimal
import json
import os
import threading
from time import monotonic

import httpx

from agent.evaluation.native_generic_runner import reviewed_runner_profile_for_task
from agent.evaluation.native_nontls_profile import XARRAY4493
from agent.evaluation.pilot_spend import reasoning_tokens
from agent.evaluation.r8_controls import (
    Approval, BATCHES, LedgerRefusal, PANEL, ROOT, admit, arm_config, slot_ledger, start_reserve, still_current,
)
from agent.evaluation.r8_inputs import Work, load_panel, SPECIAL_ROWS
from agent.evaluation.r8_metrics import Request, Trial, summarize
from agent.evaluation.model_stage import current_stage
from agent.evaluation.r8_native import run_native
from agent.evaluation.trial_spend import MAX_REQUESTS, TRIAL_LIMIT_MICROCNY, SettledTrialTransport
from agent.runtime import RunConfig, semantic_config_digest
from agent.runtime.budget import BudgetErrorCode
from agent.runtime.calls import ModelRequestRejected


def open_transport():
    return httpx.HTTPTransport(retries=0, trust_env=False)


class _Allowance(httpx.BaseTransport):
    """One serial trial. Remaining money is fixed before opening the transport."""

    def __init__(self, root, remaining, config):
        self.cap = SettledTrialTransport(
            open_transport(), root / "spend", r8_limit_microcny=min(remaining, TRIAL_LIMIT_MICROCNY),
            architect_variant=config.architect_variant, expected_output=config.model_max_output_tokens,
        )
        self.lock = threading.Lock()
        self.calls = []

    def remaining_requests(self):
        return MAX_REQUESTS - self.cap.summary()["requests"]

    def handle_request(self, request):
        with self.lock:
            stage = current_stage.get()
            if stage is None:
                raise ModelRequestRejected(BudgetErrorCode.MODEL_REQUEST_REJECTED, "MISSING_STAGE")
            before = self.cap.summary()
            if before["unknown"] or before["requests"] >= MAX_REQUESTS:
                raise ModelRequestRejected(BudgetErrorCode.MODEL_REQUEST_LIMIT_EXCEEDED, "R8_LIMIT")
            try:
                response = self.cap.handle_request(request)
                cost = self.cap.summary()["known_microcny"] - before["known_microcny"]
                body = response.json()
                usage = body["usage"]
                choices = body.get("choices")
                reason = (choices[0].get("finish_reason") if isinstance(choices, list)
                          and choices and isinstance(choices[0], dict) else None)
                if reason not in ("stop", "length", "tool_calls", "content_filter", "insufficient_system_resource"):
                    reason = None
                self.calls.append(Request(usage["prompt_tokens"], usage["completion_tokens"],
                                          Decimal(cost) / 1_000_000, stage.label, reason, reasoning_tokens(usage)))
                # Keep private reasoning out of SDK messages and graph checkpoints.
                if isinstance(choices, list):
                    redacted = False
                    for choice in choices:
                        message = choice.get("message") if isinstance(choice, dict) else None
                        if isinstance(message, dict) and "reasoning_content" in message:
                            del message["reasoning_content"]
                            redacted = True
                    if not redacted:
                        return response
                    headers = [(k, v) for k, v in response.headers.raw if k.lower() != b"content-length"]
                    response.close()
                    return httpx.Response(response.status_code, json=body, headers=headers,
                                          request=request, extensions=response.extensions)
                return response
            finally:
                if len(self.calls) < self.cap.summary()["requests"]:
                    self.calls.append(Request(None, None, None, stage.label))

    def close(self):
        self.cap.close()


@contextmanager
def _environment():
    # Same isolated pytest observer environment as the reviewed R6 closure.
    flags = dict(PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTHONDONTWRITEBYTECODE="1",
                 PYTEST_PLUGINS="", PYTEST_ADDOPTS="", PYTHONPATH="", PYTHONHOME="",
                 LANGCHAIN_TRACING_V2="false", LANGSMITH_TRACING="false")
    previous = {k: os.environ.get(k) for k in flags}
    try:
        os.environ.update(flags)
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _save(path, data):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, allow_nan=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())


def _validate(panel: list[Work], selected):
    for work, (pins, commit) in zip(panel, selected, strict=True):
        profile = reviewed_runner_profile_for_task(work.task)
        if (pins in SPECIAL_ROWS and work.task.row_sha256 != SPECIAL_ROWS[pins]):
            raise ValueError("special task drift")
        if (work.task.instance_id != pins.task_id or work.task.base_commit != commit
                or (pins is not XARRAY4493 and (profile is None or profile.pins is not pins))
                or not work.test_patch.strip() or not isinstance(work.prompt, str) or not work.prompt.strip()):
            raise ValueError("unreviewed panel")


def dispatch(args):
    approval = admit(args)
    if not isinstance(approval, Approval):
        return approval or dict(status="NOT_STARTED", reason="real_only", api_requests=0)
    with ExitStack() as stack:
        ledger = None
        if approval.global_budget is not None:
            try:
                ledger = stack.enter_context(slot_ledger(args, approval))
            except (ValueError, TypeError, KeyError, OSError, RuntimeError) as exc:
                reason = str(exc) if isinstance(exc, LedgerRefusal) else "invalid_ledger"
                return dict(status="NOT_STARTED", reason=reason, started=0, api_requests=0)
            approval = replace(approval, budget=ledger.effective)
        return _run_batch(args, approval, ledger)


def _run_batch(args, approval, ledger):
    dest = approval.directory
    selected = BATCHES[ledger.batch] if ledger else PANEL
    try:
        panel = load_panel(selected) if ledger else load_panel()
        _validate(panel, selected)
        if not still_current(args, approval):
            return dict(status="NOT_STARTED", reason="gate_drift", started=0, api_requests=0)
        base = arm_config(RunConfig(
            ROOT, dest, approval.model, 2048, (), timeout_seconds=1100, max_steps=100,
        ), approval.arm)
        # Common comparison identity. Each task also stores the actual graph digest
        # including its distinct observer path, command and workspace policy.
        digest = semantic_config_digest(base)
        rows = [Trial(p.task_id, digest, "scheduled") for p, _ in selected]
        manifest = dict(
            arm=approval.arm, agent_commit=approval.revision.commit_sha, model=approval.model.model,
            provider=approval.model.provider, thinking=base.thinking_mode, max_steps=base.max_steps,
            timeout_seconds=base.timeout_seconds, max_output_tokens=base.model_max_output_tokens,
            policy=dict(last_n_observations=base.last_n_observations,
                        research_round_limit=base.research_round_limit,
                        local_retry_limit=base.local_retry_limit, repair_policy=base.repair_policy.value),
            price_sha256=approval.price_sha256, ci_receipt_sha256=approval.receipt_sha256,
            budget_microcny=approval.budget, trial_limit_microcny=TRIAL_LIMIT_MICROCNY,
            panel={p.task_id: dict(base_commit=sha, image=p.image) for p, sha in selected},
        )
        if base.compact_exchanges:
            manifest["policy"]["compact_exchanges"] = True
        if base.architect_variant:
            manifest["policy"].update(base.architect_variant.metadata())
        if base.thinking_mode != "disabled":
            manifest["policy"].update(thinking_mode=base.thinking_mode, max_output_tokens=base.model_max_output_tokens)
        if base.format_retry_limit:
            manifest["policy"]["format_retry_limit"] = base.format_retry_limit
        dest.mkdir(mode=0o700, exist_ok=False)
        if ledger:
            for i, work in enumerate(panel):
                root = dest / work.task.instance_id
                root.mkdir()
                panel[i] = work.prepare(root)
            if not still_current(args, approval):
                return dict(status="NOT_STARTED", reason="gate_drift", started=0, api_requests=0)
            manifest.update(cohort_mode="main16", batch_id=ledger.batch)
            for pins, _ in selected:
                manifest["panel"][pins.task_id].update(
                    lease_seconds=pins.lease_limit_seconds, timeout_seconds=pins.lease_limit_seconds - 100,
                )
        _save(dest / "plan.json", {**manifest, "semantic_config_digest": digest})
    except Exception:
        return dict(status="NOT_STARTED", reason="panel_preflight", started=0, api_requests=0)

    receipts = {}
    left, held, stop = approval.budget, 0, None
    for i, work in enumerate(panel):
        if i and not still_current(args, approval):
            stop = "gate_drift"
            break
        # Each task gets a fresh allowance. Only the cohort balance carries over.
        if left < start_reserve(approval.arm):
            stop = "budget_exhausted"
            break
        root = dest / work.task.instance_id
        if ledger:
            try:
                ledger.append("CLAIMED", work.task.instance_id)
            except (OSError, ValueError):
                stop = "claim_write_failed"
                break
        started = monotonic()
        guard = None
        try:
            if not ledger:
                root.mkdir()
            guard = _Allowance(root, left, base)
            with _environment(), httpx.Client(transport=guard, trust_env=False, follow_redirects=False) as client:
                rows[i] = run_native(work, base, approval.revision, root, client, rows[i], guard.remaining_requests)
        except Exception:
            # Never discard a graph result when the HTTP client or environment exits.
            if rows[i].state == "scheduled":
                rows[i] = replace(rows[i], state="started", reason="native_execution_failed",
                                  cleanup="UNKNOWN", seconds={"failed": monotonic()-started})
            else:
                rows[i] = replace(rows[i], cleanup="UNKNOWN", seal="",
                                  audit_issues=rows[i].audit_issues + ("trial_exit_failed",))
            stop = "native_execution_failed"
        if rows[i].state == "started":
            stop = "native_execution_failed"
        spend = dict(known_microcny=0, held_microcny=0, unknown=False)
        if guard is not None:
            spend = guard.cap.summary()
            rows[i] = replace(rows[i], requests=tuple(guard.calls))
            left -= spend["upper_microcny"]
            held += spend["held_microcny"]
            if spend["unknown"]:
                stop = "unknown_spend"
        snapshot = summarize(rows)
        stop = stop or snapshot["stop_reason"]
        detail = snapshot["trials"][i]
        if ledger:
            receipt = _receipt(rows[i], detail, spend, ledger)
            receipt["global_ledger_summary"] = _balance(ledger, left, held, spend["unknown"])
            receipts[i] = receipt
            try:
                ledger.append("FINISHED", work.task.instance_id, **{
                    k: receipt[k] for k in ("settled_microcny", "held_microcny", "unknown",
                                             "resolved", "status", "cleanup_status")
                })
            except (OSError, ValueError):
                stop = "finish_write_failed"
            detail = receipt
        try:
            _save(dest / f"trial-{i+1}.json", detail)
        except OSError:
            stop = "trial_write_failed"
        if stop:
            break

    report = dict(summarize(rows), **manifest, held_microcny=held, stop_reason=stop,
                  status="STOPPED" if stop else "COMPLETED")
    if ledger:
        for i, receipt in receipts.items():
            report["trials"][i] = receipt
        unknown = any(r["unknown"] for r in receipts.values())
        report["global_ledger_summary"] = _balance(ledger, left, held, unknown)
        report["owner_sealed"] = bool(receipts) and all(r["owner_sealed"] for r in receipts.values())
        if unknown:
            report["conservative_cny"] = "UNKNOWN"
        report["cleanup_status"] = "CLEANED" if report["owner_sealed"] else "UNKNOWN"
        for key in ("f2p", "p2p"):
            for suffix in ("_count", "_passed"):
                report[key + suffix] = sum(r[key + suffix] for r in receipts.values())
    if stop == "unknown_spend":
        report["conservative_cny"] = "UNKNOWN"
    try:
        _save(dest / "summary.json", report)
    except OSError:
        report.update(status="STOPPED", report_error="summary_write_failed")
    return report


def _balance(ledger, left, held, unknown):
    # The same debit reduces both balances, so checking the smaller limit suffices.
    settled = ledger.prior + ledger.effective - left - held
    return dict(global_budget_microcny=ledger.budget, prior_settled_microcny=ledger.prior,
                effective_batch_budget_microcny=ledger.effective, settled_microcny=settled,
                held_microcny=held, global_remaining_microcny=ledger.budget - settled - held,
                unknown=unknown)


def _receipt(row, detail, spend, ledger):
    one = summarize([row])
    result = dict(detail, cohort_mode="main16", batch_id=ledger.batch, task_id=row.task,
                  status=row.state, cleanup_status=row.cleanup, owner_sealed=row.cleaned(),
                  settled_microcny=spend["known_microcny"], held_microcny=spend["held_microcny"],
                  unknown=spend["unknown"], edit_counts=one["edits"])
    for key in ("api_requests", "known_input_tokens", "known_output_tokens", "known_reasoning_tokens", "conservative_cny"):
        result[key] = one[key]
    for key in ("f2p", "p2p"):
        result[key + "_count"] = len(detail[key])
        result[key + "_passed"] = sum(c["post"] == "PASSED" for c in detail[key])
    return result
