"""One native attempt series. No admission or grading shortcuts for feedback arms."""

from collections import Counter
from contextlib import closing
from contextvars import ContextVar
from dataclasses import replace
import shutil
import sqlite3
from time import monotonic
from uuid import uuid4

from langchain_core.messages import HumanMessage
from langchain_deepseek import ChatDeepSeek
from langgraph.checkpoint.sqlite import SqliteSaver

from agent.evaluation import native_nontls_lease as ownership
from agent.evaluation.native_flask5063.candidate import member_spec
from agent.evaluation.native_flask5063_runner import NativeFlask5063Runner
from agent.evaluation.native_nontls_profile import FLASK5063, SYMPY14308, XARRAY4493
from agent.evaluation.native_sympy14308_runner import NativeSympy14308Runner
from agent.evaluation.native_xarray4493 import candidate, container
from agent.evaluation.native_xarray4493_runner import NativeXarray4493Runner
from agent.evaluation.native_generic_candidate import prepare_generic_candidate
from agent.evaluation.native_generic_runner import GenericNoTlsNativeRunner, reviewed_runner_profile_for_task
from agent.evaluation.native_graph import native_graph_factory
from agent.evaluation.r8_metrics import Case, MeasuredEditor
from agent.evaluation.repository_observer import tree_fingerprint
from agent.evaluation.repository_runtime import build_repository_runtimes
from agent.outcome import WorkflowOutcome
from agent.runtime import RunIdentity, StartRequest, WorkspaceIdentity, semantic_config_digest
from agent.runtime.checkpointing import checkpoint_serializer
from agent.runtime.durable import DurableRunStatus, start_run
from agent.runtime.trajectory import JsonlEventSink


request_stage = ContextVar("r8_request_stage", default="architect")


def _in_stage(stage, call):
    def invoke(values):
        token = request_stage.set(stage)
        try:
            return call(values)
        finally:
            request_stage.reset(token)
    return invoke


def _dependencies(config, policy, client, edits, breakdown, remaining_requests):
    def factory(settings, *, max_output_tokens, request_timeout_seconds, max_retries):
        if max_retries != 0 or max_output_tokens != config.model_max_output_tokens:
            raise ValueError("unapproved model limits")
        return ChatDeepSeek(
            model=settings.model, base_url=settings.base_url, api_key=settings.api_key,
            max_tokens=max_output_tokens, max_retries=0, timeout=request_timeout_seconds,
            extra_body={"thinking": {"type": config.thinking_mode}}, http_client=client,
        )

    dependencies = build_repository_runtimes(
        config.model, config.workspace_root, model_factory=factory, policy=policy, json_plan=True,
        max_output_tokens=config.model_max_output_tokens, thinking_mode=config.thinking_mode,
    )
    source = dependencies.developer
    developer = replace(
        source, remaining_model_requests=remaining_requests,
        research_atomic_task=_in_stage("research", source.research_atomic_task),
        propose_existing_file_edit=_in_stage("edit", source.propose_existing_file_edit),
        propose_new_file=_in_stage("edit", source.propose_new_file),
        edit_executor=lambda: MeasuredEditor(source.edit_executor(), edits, breakdown),
    )
    return replace(dependencies, developer=developer)


def _checkpoint(runtime, identity, state):
    uri = (runtime / "checkpoints.sqlite").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        saver = SqliteSaver(db, serde=checkpoint_serializer())
        cp = saver.get_tuple({"configurable": {"thread_id": identity.thread_id}})
        if not cp or db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            return False
        saved = cp.checkpoint["channel_values"]
        # MsgPack restores tuple channels as lists, including nested failure signatures.
        def canonical(value):
            if type(value) in (tuple, list):
                return tuple(canonical(item) for item in value)
            return value

        return all(canonical(saved.get(k)) == canonical(state.get(k)) for k in (
            "native_resource_seal", "verification_attempts", "repair_attempts",
            "repair_failure_signatures", "repair_patch_digests", "applied_repair_policy", "outcome",
        ))


def _cases(ids, observations):
    before = dict(observations[0].parsed.cases) if observations else {}
    after = dict(observations[-1].parsed.cases) if len(observations) > 1 else {}
    return tuple(Case(name, before.get(name, "UNKNOWN"), after.get(name, "NOT_RUN")) for name in ids)


def _runner(work, materials, profile, identity, model_sha, **roots):
    task = work.task
    if task.instance_id == FLASK5063.task_id:
        return NativeFlask5063Runner(task, identity, test_patch=work.test_patch, **roots)
    if task.instance_id == SYMPY14308.task_id:
        return NativeSympy14308Runner(materials.sympy, identity, **roots)
    if task.instance_id == XARRAY4493.task_id:
        return NativeXarray4493Runner(
            task, identity, materials_root=materials.materials_root, material_manifest=materials.manifest,
            test_patch=work.test_patch, execution_deadline=roots["lease"]["deadline"], **roots,
        )

    def prepare(snapshot, directory, end):
        return prepare_generic_candidate(
            profile, snapshot, baseline_root=materials.baseline, task=task, test_patch=work.test_patch,
            directory=directory, execution_deadline=end, expected_model_tree_sha256=model_sha,
            support_files=materials.support,
        )

    return GenericNoTlsNativeRunner(
        profile, task, identity, expected_model_tree_sha256=model_sha, prepare_candidate=prepare,
        expected_image=profile.pins.image, pandas_root=materials.pandas_root, **roots,
    )


def run_native(work, base, revision, root, client, trial, remaining_requests):
    task = work.task
    profile = reviewed_runner_profile_for_task(task)
    special = task.instance_id == XARRAY4493.task_id
    pins = XARRAY4493 if special else profile.pins
    policy = candidate.fixed_policy() if special else profile.candidate_policy
    start = monotonic()
    materials = work.prepared or work.bundle(root, profile)
    baseline = materials.baseline
    generation, runtime, owner = root / "generation", root / "runtime", root / "owner"
    limit = policy.max_entries
    model_sha = tree_fingerprint(baseline, max_entries=limit)
    shutil.copytree(baseline, generation)
    identity = RunIdentity("r8-" + uuid4().hex, "thread-" + uuid4().hex,
                           task.instance_id, WorkspaceIdentity.from_root(generation))
    edits = {}
    breakdown = Counter()

    if special:
        owner_context = container.lease_owner(owner, execution_deadline=monotonic() + pins.lease_limit_seconds,
                                              material_archive=materials.archive)
    else:
        owner_context = ownership.lease_owner(owner, pins=pins, timeout_seconds=pins.lease_limit_seconds)
    try:
        with owner_context as lease:
            runner = _runner(
                work, materials, profile, identity, model_sha, baseline_root=baseline, generation_root=generation,
                control_root=root / "control", runtime_root=runtime, lease=lease, owner_root=owner,
            )
            config = replace(base, workspace_root=generation, runtime_root=runtime,
                             timeout_seconds=pins.lease_limit_seconds - 100, verification_specs=(runner.spec,))
            deps = _dependencies(config, policy, client, edits, breakdown, remaining_requests)
            config = replace(config, access_policy=deps.access_policy)
            request = StartRequest(identity, semantic_config_digest(config), revision)
            sink = JsonlEventSink(runtime)
            ready = monotonic()
            result = start_run(
                config, request, {"implementation_research_scratchpad": [HumanMessage(work.prompt)]},
                graph_factory=native_graph_factory(runner, identity, sink, deps), event_sink=sink,
            )
            end = monotonic()
    finally:
        recovery = ownership.recover(owner, pins=pins) if owner.exists() else {}

    state = result.state or {}
    audit = runner.bind_attempts(result, runtime_root=runtime)
    observations = tuple(runner.native_attempts) if special else runner.observed_attempts
    if pins is FLASK5063:
        task = member_spec(task)
    seal = state.get("native_resource_seal")
    persisted = _checkpoint(runtime, identity, state)
    cleaned = (persisted and seal == dict(profile=pins.key, status="CLEANED", code="owner_sealed")
               and recovery.get("status") == "CLEANED" and recovery.get("cleanup_complete") is True
               and recovery.get("restart_permitted") is False)
    checked = observations[-1].identity.source_sha256 if len(observations) > 1 else ""
    accepted = getattr(state.get("acceptance"), "accepted", False) is True
    audited = (audit.resolved and result.repair_policy is config.repair_policy
               and len(audit.bindings) == len(observations) == 2 + state.get("repair_attempts", 0)
               and audit.bindings[-1].source_sha256 == checked)
    return replace(
        trial, state="finished", run_config_digest=request.run_config_digest,
        graph_completed=result.status is DurableRunStatus.COMPLETED
                        and state.get("outcome") is WorkflowOutcome.COMPLETED,
        accepted=accepted, audited=audited, audit_issues=tuple(audit.issues),
        reason=result.error_code or result.status.value,
        infra_error="native_verification_error" if len(observations) < 2 and not result.error_code else "",
        cleanup="CLEANED" if cleaned else "UNKNOWN", seal="owner_sealed" if cleaned else "",
        checked_sha256=checked, final_sha256=tree_fingerprint(generation, max_entries=limit),
        expected_f2p=task.fail_to_pass, expected_p2p=task.pass_to_pass,
        f2p=_cases(task.fail_to_pass, observations), p2p=_cases(task.pass_to_pass, observations),
        edit_breakdown=dict(breakdown), edits=tuple(edits.values()), repairs=state.get("repair_attempts", 0),
        seconds={"setup": ready-start, "graph": end-ready, "cleanup_audit": monotonic()-end},
    )
