"""One fresh, non-resumable R8 arm. The provider is reachable only after admission."""

from contextlib import contextmanager
from dataclasses import replace
from decimal import Decimal
import json
import os
import threading
from time import monotonic

import httpx

from agent.evaluation.native_generic_runner import reviewed_runner_profile_for_task
from agent.evaluation.pilot_spend import RESERVE_MICROCNY
from agent.evaluation.r8_controls import Approval, PANEL, ROOT, admit, arm_config, still_current
from agent.evaluation.r8_inputs import Work, load_panel
from agent.evaluation.r8_metrics import Request, Trial, summarize
from agent.evaluation.r8_native import run_native
from agent.evaluation.trial_spend import MAX_REQUESTS, TRIAL_LIMIT_MICROCNY, SettledTrialTransport
from agent.runtime import RunConfig, semantic_config_digest
from agent.runtime.budget import BudgetErrorCode
from agent.runtime.calls import ModelRequestRejected


def open_transport():
    return httpx.HTTPTransport(retries=0, trust_env=False)


class _Allowance(httpx.BaseTransport):
    """One serial trial. Remaining money is fixed before opening the transport."""

    def __init__(self, root, remaining):
        self.cap = SettledTrialTransport(open_transport(), root / "spend")
        self.limit = min(remaining, TRIAL_LIMIT_MICROCNY)
        self.lock = threading.Lock()
        self.calls = []
        self.exhausted = False

    def handle_request(self, request):
        with self.lock:
            before = self.cap.summary()
            if (before["unknown"] or before["requests"] >= MAX_REQUESTS
                    or before["upper_microcny"] + RESERVE_MICROCNY > self.limit):
                self.exhausted = True
                raise ModelRequestRejected(BudgetErrorCode.MODEL_REQUEST_LIMIT_EXCEEDED, "R8_LIMIT")
            try:
                response = self.cap.handle_request(request)
                cost = self.cap.summary()["known_microcny"] - before["known_microcny"]
                usage = response.json()["usage"]
                self.calls.append(Request(usage["prompt_tokens"], usage["completion_tokens"],
                                          Decimal(cost) / 1_000_000))
                return response
            finally:
                if len(self.calls) < self.cap.summary()["requests"]:
                    self.calls.append(Request(None, None, None))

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


def _validate(panel: list[Work]):
    for work, (pins, commit) in zip(panel, PANEL, strict=True):
        profile = reviewed_runner_profile_for_task(work.task)
        if (profile is None or profile.pins is not pins or work.task.base_commit != commit
                or not isinstance(work.prompt, str) or not work.prompt.strip()):
            raise ValueError("unreviewed panel")


def dispatch(args):
    approval = admit(args)
    if not isinstance(approval, Approval):
        return approval or dict(status="NOT_STARTED", reason="real_only", api_requests=0)
    dest = approval.directory
    try:
        panel = load_panel()
        _validate(panel)
        if not still_current(args, approval):
            return dict(status="NOT_STARTED", reason="gate_drift", started=0, api_requests=0)
        base = arm_config(RunConfig(
            ROOT, dest, approval.model, 2048, (), timeout_seconds=1100, max_steps=100,
        ), approval.arm)
        # Common comparison identity. Each task also stores the actual graph digest
        # including its distinct observer path, command and workspace policy.
        digest = semantic_config_digest(base)
        rows = [Trial(p.task_id, digest, "scheduled") for p, _ in PANEL]
        manifest = dict(
            arm=approval.arm, agent_commit=approval.revision.commit_sha, model=approval.model.model,
            provider=approval.model.provider, thinking="disabled", max_steps=base.max_steps,
            timeout_seconds=base.timeout_seconds, max_output_tokens=base.model_max_output_tokens,
            policy=dict(last_n_observations=base.last_n_observations,
                        research_round_limit=base.research_round_limit,
                        local_retry_limit=base.local_retry_limit, repair_policy=base.repair_policy.value),
            price_sha256=approval.price_sha256, ci_receipt_sha256=approval.receipt_sha256,
            budget_microcny=approval.budget, trial_limit_microcny=TRIAL_LIMIT_MICROCNY,
            panel={p.task_id: dict(base_commit=sha, image=p.image) for p, sha in PANEL},
        )
        dest.mkdir(mode=0o700, exist_ok=False)
        _save(dest / "plan.json", {**manifest, "semantic_config_digest": digest})
    except Exception:
        return dict(status="NOT_STARTED", reason="panel_preflight", started=0, api_requests=0)

    left, held, stop = approval.budget, 0, None
    for i, work in enumerate(panel):
        if i and not still_current(args, approval):
            stop = "gate_drift"
            break
        if left < RESERVE_MICROCNY:
            stop = "budget_exhausted"
            break
        root = dest / work.task.instance_id
        started = monotonic()
        guard = None
        try:
            root.mkdir()
            guard = _Allowance(root, left)
            with _environment(), httpx.Client(transport=guard, trust_env=False, follow_redirects=False) as client:
                rows[i] = run_native(work, base, approval.revision, root, client, rows[i])
        except Exception:
            # No provider or environment text may reach the report.
            rows[i] = replace(rows[i], state="started", reason="native_execution_failed",
                              cleanup="UNKNOWN", seconds={"failed": monotonic()-started})
            stop = "native_execution_failed"
        if guard is not None:
            spend = guard.cap.summary()
            rows[i] = replace(rows[i], requests=tuple(guard.calls))
            left -= spend["upper_microcny"]
            held += spend["held_microcny"]
            if spend["unknown"]:
                stop = "unknown_spend"
            elif guard.exhausted:
                stop = "budget_exhausted"
        snapshot = summarize(rows)
        stop = stop or snapshot["stop_reason"]
        try:
            _save(dest / f"trial-{i+1}.json", snapshot["trials"][i])
        except OSError:
            stop = "trial_write_failed"
        if stop:
            break

    report = dict(summarize(rows), **manifest, held_microcny=held, stop_reason=stop,
                  status="STOPPED" if stop else "COMPLETED")
    if stop == "unknown_spend":
        report["conservative_cny"] = "UNKNOWN"
    try:
        _save(dest / "summary.json", report)
    except OSError:
        report.update(status="STOPPED", report_error="summary_write_failed")
    return report
