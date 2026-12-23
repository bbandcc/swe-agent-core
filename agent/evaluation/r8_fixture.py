"""Authored fake-model controls. No subprocess checks, native receipts or provider calls."""

from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import tool

from agent.architect.graph import create_architect_workflow
from agent.architect.models import ResearchEvaluation, ResearchStep
from agent.architect.runtime import ArchitectRuntime
from agent.common.entities import AtomicTask, ImplementationPlan, ImplementationTask
from agent.developer.editing import DeveloperEditExecutor
from agent.developer.graph import create_developer_workflow
from agent.developer.runtime import DeveloperRuntime
from agent.editing import EditStatus, WorkspaceEditor
from agent.evaluation.native_graph import NATIVE_ARCHITECT_RESEARCH_ROUNDS
from agent.evaluation.r8_metrics import Case, Trial, summarize
from agent.graph import create_workflow_graph
from agent.outcome import WorkflowOutcome
from agent.runtime import RunConfig, semantic_config_digest
from agent.runtime.graph_policy import bind_graph_runtimes
from agent.verification import (
    REPORT_SCHEMA, VerificationCase, VerificationCaseStatus, VerificationCheckStatus,
    VerificationReport, VerificationResult,
)
from agent.verification.workflow import ReviewedVerificationInputs


_VERSIONS = (b"value = 1\n", b"value = 2\n", b"value = 3\n")


@tool
def inspect_fixture() -> str:
    """Return a fixed observation for the fixture."""
    return "fixture observation"


class _Check:
    def __init__(self, root):
        self.execution_root = root
        self.snapshots = []
        self.seconds = 0.0

    def run(self, spec):
        start = monotonic()
        data = (self.execution_root / "app.py").read_bytes()
        self.snapshots.append(data)
        passed = data == _VERSIONS[2]
        result = VerificationResult.create(
            name=spec.name, argv=spec.argv, cwd=spec.cwd, exit_code=0 if passed else 1,
            status=VerificationCheckStatus.PASS if passed else VerificationCheckStatus.FAIL,
            report=VerificationReport(spec.name, REPORT_SCHEMA, (
                VerificationCase(spec.name, "fix", "pass" if passed else "fail"),
                VerificationCase(spec.name, "keep", VerificationCaseStatus.PASS),
            )),
        )
        self.seconds += monotonic() - start
        return result


def _trial(config, root, scenario):
    target = root / "app.py"
    target.write_bytes(_VERSIONS[0])
    runner = _Check(root)
    plan = ImplementationPlan(tasks=[ImplementationTask(
        file_path="workspace_repo/app.py", logical_task="update value",
        atomic_tasks=[AtomicTask(atomic_task="set value to 3")],
    )])
    rounds = 0

    def research(_):
        nonlocal rounds
        rounds += 1
        return AIMessage("", tool_calls=[
            {"name": "inspect_fixture", "args": {}, "id": f"round-{rounds}"},
        ])

    # Five completed developer tool rounds expose C1's four-round window.
    observations = 0
    masked = 0

    def inspect(values):
        nonlocal observations, masked
        if observations == 5:
            messages = values["atomic_implementation_research"]
            masked = sum("[MASKED]" in str(message.content) for message in messages)
            return AIMessage("ready")
        observations += 1
        return AIMessage("", tool_calls=[
            {"name": "inspect_fixture", "args": {}, "id": f"dev-{observations}"},
        ])

    edits = []

    def propose(values):
        feedback = values["verification_feedback"]
        if feedback.get("local_edit"):
            edits[-1] = "corrected"
            old, new = 1, 3
        elif feedback:
            edits.append("first")
            old, new = 2, 3
        elif scenario == "retry":
            edits.append("rejected")
            old, new = 99, 3
        else:
            edits.append("first")
            old, new = 1, 2
        return f"<<<<<<< SEARCH\nvalue = {old}\n=======\nvalue = {new}\n>>>>>>> REPLACE"

    architect, developer = bind_graph_runtimes(
        config,
        ArchitectRuntime(
            lambda _: ResearchStep(reasoning="locate", hypothesis="app.py"),
            lambda _: ResearchEvaluation(reasoning="relevant", is_valid=True),
            research, lambda _: plan, lambda: "app.py",
        ),
        DeveloperRuntime(
            lambda: DeveloperEditExecutor(WorkspaceEditor(root)), lambda: "app.py",
            inspect, propose, propose,
        ),
        default_rounds=NATIVE_ARCHITECT_RESEARCH_ROUNDS,
    )
    admission = ReviewedVerificationInputs(
        workspace_root=root, runner=runner, specs=config.verification_specs,
        file_versions={"app.py": _VERSIONS},
    )
    graph = create_workflow_graph(
        architect=create_architect_workflow(architect, research_tools=[inspect_fixture]),
        developer=create_developer_workflow(developer, research_tools=[inspect_fixture]),
        verification_specs=config.verification_specs, verification_runner=runner,
        reviewed_inputs=admission, workspace_root=root, repair_policy=config.repair_policy,
    ).compile()
    started = monotonic()
    result = graph.invoke({"implementation_research_scratchpad": [HumanMessage("update value")]})
    elapsed = monotonic() - started
    if rounds != architect.research_round_limit or not runner.snapshots or not edits:
        raise RuntimeError("fixture failed before observation")
    if result["last_edit_result"].status is not EditStatus.APPLIED:
        edits[-1] = "retry_failed" if edits[-1] == "corrected" else "rejected"

    has_post = len(runner.snapshots) > 1
    checked = runner.snapshots[-1]
    status = "PASSED" if checked == _VERSIONS[2] else "FAILED"
    acceptance = result.get("acceptance")
    trial = Trial(
        "fixture/" + scenario, semantic_config_digest(config), "finished", synthetic=True,
        graph_completed=result["outcome"] == WorkflowOutcome.COMPLETED,
        accepted=bool(acceptance and acceptance.accepted),
        audited=runner.snapshots[0] == _VERSIONS[0] and len(runner.snapshots) >= 2,
        checked_sha256=sha256(checked).hexdigest(), final_sha256=sha256(target.read_bytes()).hexdigest(),
        expected_f2p=("fix",), expected_p2p=("keep",),
        f2p=(Case("fix", "FAILED", status if has_post else "NOT_RUN"),),
        p2p=(Case("keep", "PASSED", "PASSED" if has_post else "NOT_RUN"),),
        edits=tuple(edits), repairs=result.get("repair_attempts", 0),
        seconds={"verification": runner.seconds, "graph_other": elapsed - runner.seconds},
    )
    return trial, rounds, masked


def simulate(config: RunConfig) -> dict:
    rows, rounds, masked = [], [], []
    for index, scenario in enumerate(("retry", "repair")):
        start = monotonic()
        with TemporaryDirectory(prefix="r8-fixture-") as tmp:
            root = Path(tmp).resolve()
            trial, count, folded = _trial(replace(config, workspace_root=root), root, scenario)
            rounds.append(count)
            masked.append(folded)
        # This proves only local fixture cleanup. Never fabricate a native owner seal.
        if root.exists():
            raise RuntimeError("fixture cleanup unknown")
        other = monotonic() - start - sum(trial.seconds.values())
        rows.append(replace(trial, cleanup="CLEANED", seal="fixture_removed",
                            seconds={**trial.seconds, "setup_and_cleanup": other}))
        if index == 0 and summarize(rows)["stop_reason"]:
            rows.append(Trial("fixture/repair", trial.digest, "scheduled", synthetic=True))
            break
    return dict(summarize(rows), observed_rounds=rounds, masked_observations=masked)
