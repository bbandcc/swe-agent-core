from decimal import Decimal
import tempfile
import sqlite3
import json
import unittest
from pathlib import Path

from langchain_core.messages import AIMessage
from langgraph.checkpoint.sqlite import SqliteSaver

from agent.common.entities import (
    AtomicTask,
    ImplementationPlan,
    ImplementationTask,
    PlanStatus,
)
from agent.config import ModelSettings
from agent.developer.graph import DeveloperRuntime, create_developer_workflow
from agent.developer.runtime import DEFAULT_MAX_RESEARCH_TURNS, default_developer_runtime
from agent.developer.state import DeveloperErrorCode, DeveloperStatus
from agent.editing import EditErrorCode, EditStatus, WorkspaceEditor
from agent.developer.editing import DeveloperEditExecutor
from agent.workspace import WorkspaceAccessPolicy, workspace_root_scope
from agent.tools.codemap import get_raw_file_content
from agent.tools.search import search_keyword_in_directory
from agent.runtime import (
    BudgetSnapshot,
    DurableBudgetBoundary,
    RunConfig,
    TokenPricing,
    semantic_config_digest,
)
from agent.runtime.checkpointing import checkpoint_serializer
from agent.runtime.graph_policy import bind_graph_runtimes
from agent.verification import VerificationSpec
from helpers.prompts import markdown_to_prompt_template


def search_replace_block(old_text: str, new_text: str) -> str:
    return (
        f"<<<<<<< SEARCH\n{old_text}\n=======\n"
        f"{new_text}\n>>>>>>> REPLACE"
    )


def implementation_plan(path: str = "./workspace_repo/app.py") -> ImplementationPlan:
    return ImplementationPlan(
        tasks=[
            ImplementationTask(
                file_path=path,
                logical_task="更新返回值",
                atomic_tasks=[
                    AtomicTask(atomic_task="把返回值从 41 改为 42")
                ],
            )
        ]
    )


class DeveloperWorkflowTests(unittest.TestCase):
    def raw_view_fixture(self, root):
        """Three trusted proposals exercise raw reads between real stages."""
        target = root / "app.py"
        target.write_bytes(b"value = 1\n")
        seen = []

        def research(values):
            messages = values["atomic_implementation_research"]
            if not messages:
                return AIMessage(content="", tool_calls=[{
                    "name": "get_raw_file_content", "args": {"file_path": "app.py"},
                    "id": "raw-" + values["development_task"],
                    "type": "tool_call",
                }])
            evidence = "\n".join(str(m.content) for m in messages)
            self.assertIn("[UNTRUSTED EVIDENCE]", evidence)
            self.assertNotIn("INCOMPLETE TOOL EXCHANGE", evidence)
            self.assertIn('"view": "working"', evidence)
            self.assertIn('"source_hash":', evidence)
            expected = values["file_content"]
            self.assertIn(json.dumps(expected)[1:-1], evidence)
            self.assertEqual(target.read_bytes(), b"value = 1\n")
            seen.append(expected)
            return AIMessage(content="ready")

        def propose(values):
            old = values["file_content"].rstrip("\n")
            value = int(old[-1])
            return search_replace_block(old, f"value = {value + 1}")

        runtime = DeveloperRuntime(
            edit_executor=lambda: DeveloperEditExecutor(WorkspaceEditor(root)),
            load_codebase_structure=lambda: "app.py",
            research_atomic_task=research,
            propose_existing_file_edit=propose,
            propose_new_file=lambda _: self.fail("unexpected create"),
        )
        plan = ImplementationPlan(tasks=[ImplementationTask(
            file_path="app.py", logical_task="three stages",
            atomic_tasks=[AtomicTask(atomic_task=str(n)) for n in range(3)],
        )])
        return runtime, plan, seen

    def test_real_developer_toolnode_reads_latest_stage_and_renders_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            runtime, plan, seen = self.raw_view_fixture(root)
            with workspace_root_scope(root):
                result = create_developer_workflow(
                    runtime, research_tools=[get_raw_file_content]
                ).invoke({"implementation_plan": plan})
            self.assertEqual(seen, ["value = 1\n", "value = 2\n", "value = 3\n"])
            self.assertEqual(result["developer_status"], DeveloperStatus.COMPLETED)
            self.assertEqual((root / "app.py").read_bytes(), b"value = 4\n")

    def test_working_raw_survives_sqlite_close_reopen_with_shared_budget(self):
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory).resolve()
            root = parent / "workspace"
            root.mkdir()
            runtime, plan, seen = self.raw_view_fixture(root)
            config = {"configurable": {"thread_id": "working-raw"}}
            developer = create_developer_workflow(
                runtime, research_tools=[get_raw_file_content],
                budget_boundary=DurableBudgetBoundary("raw-run", clock=lambda: 100.0),
                run_id="raw-run", task_id="raw-task",
            )
            with workspace_root_scope(root):
                with sqlite3.connect(parent / "checkpoint.sqlite", check_same_thread=False) as connection:
                    saver = SqliteSaver(connection, serde=checkpoint_serializer())
                    first = developer.builder.compile(
                        checkpointer=saver, interrupt_after=["stage_diff_for_task"]
                    )
                    first.invoke({
                        "implementation_plan": plan,
                        "budget": BudgetSnapshot.create(max_steps=30, max_cost_usd=None, deadline_at=200.0),
                    }, config, durability="sync")
                    before = first.get_state(config).values
                    self.assertEqual(before["current_file_transaction"].working_content, "value = 2\n")
                    self.assertEqual((root / "app.py").read_bytes(), b"value = 1\n")
                    used = before["budget"].steps_used
                # sqlite3 context commits but does not close; explicitly close
                # before constructing the fresh connection and compiled graph.
                connection.close()
                with sqlite3.connect(parent / "checkpoint.sqlite", check_same_thread=False) as reopened:
                    saver = SqliteSaver(reopened, serde=checkpoint_serializer())
                    resumed = developer.builder.compile(checkpointer=saver)
                    after = resumed.invoke(None, config, durability="sync")
                    self.assertEqual(after["developer_status"], DeveloperStatus.COMPLETED)
                    self.assertGreater(after["budget"].steps_used, used)
                    self.assertEqual(after["budget"].steps_used, 12)
                    self.assertEqual(after["budget"].active, ())
                    self.assertIsNone(after["pending_write"])
                reopened.close()
            self.assertEqual(seen, ["value = 1\n", "value = 2\n", "value = 3\n"])
            self.assertEqual((root / "app.py").read_bytes(), b"value = 4\n")

    def test_protected_plan_target_is_rejected_before_model_work(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executor = DeveloperEditExecutor(
                WorkspaceEditor(root, access_policy=WorkspaceAccessPolicy())
            )
            runtime = DeveloperRuntime(
                edit_executor=lambda: executor,
                load_codebase_structure=lambda: self.fail("workspace was scanned"),
                research_atomic_task=lambda _: self.fail("research was called"),
                propose_existing_file_edit=lambda _: self.fail("edit was called"),
                propose_new_file=lambda _: self.fail("create was called"),
            )
            result = create_developer_workflow(
                runtime, research_tools=[]
            ).invoke({"implementation_plan": implementation_plan(".git/config")})

            self.assertEqual(result["developer_status"], DeveloperStatus.FAILED)
            self.assertEqual(
                result["last_edit_result"].error_code,
                EditErrorCode.WRITE_DENIED,
            )
            self.assertEqual(result["current_task_idx"], 0)

    def test_advances_only_after_edit_is_applied(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "app.py"
            target.write_text(
                "def answer():\n    return 41\n", encoding="utf-8", newline=""
            )
            executor = DeveloperEditExecutor(WorkspaceEditor(root))
            runtime = DeveloperRuntime(
                edit_executor=lambda: executor,
                load_codebase_structure=lambda: "app.py",
                research_atomic_task=lambda _: AIMessage(content="ready"),
                propose_existing_file_edit=lambda _: search_replace_block(
                    "    return 41", "    return 42"
                ),
                propose_new_file=lambda _: self.fail("new-file model was called"),
            )

            graph = create_developer_workflow(runtime, research_tools=[])
            result = graph.invoke({"implementation_plan": implementation_plan()})

            self.assertEqual(result["current_task_idx"], 1)
            self.assertEqual(result["last_edit_result"].status, EditStatus.APPLIED)
            self.assertEqual(
                target.read_text(encoding="utf-8"),
                "def answer():\n    return 42\n",
            )

    def test_does_not_advance_rejected_or_noop_edit(self) -> None:
        cases = (
            (
                search_replace_block("missing", "new"),
                EditStatus.REJECTED,
                EditErrorCode.MATCH_NOT_FOUND,
            ),
            (
                search_replace_block("value = 1", "value = 1"),
                EditStatus.NOOP,
                None,
            ),
        )
        for model_output, expected_status, expected_error in cases:
            with self.subTest(status=expected_status), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                target = root / "app.py"
                target.write_text("value = 1\n", encoding="utf-8", newline="")
                executor = DeveloperEditExecutor(WorkspaceEditor(root))
                runtime = DeveloperRuntime(
                    edit_executor=lambda: executor,
                    load_codebase_structure=lambda: "app.py",
                    research_atomic_task=lambda _: AIMessage(content="ready"),
                    propose_existing_file_edit=lambda _: model_output,
                    propose_new_file=lambda _: self.fail("new-file model was called"),
                )

                result = create_developer_workflow(
                    runtime, research_tools=[]
                ).invoke({"implementation_plan": implementation_plan()})

                self.assertEqual(result["current_task_idx"], 0)
                self.assertEqual(
                    result["last_edit_result"].status, expected_status
                )
                self.assertEqual(
                    result["last_edit_result"].error_code, expected_error
                )
                self.assertEqual(
                    target.read_text(encoding="utf-8"), "value = 1\n"
                )

    def test_rejects_implicit_empty_plan_before_calling_dependencies(self) -> None:
        runtime = DeveloperRuntime(
            edit_executor=lambda: self.fail("workspace was accessed"),
            load_codebase_structure=lambda: self.fail("workspace was scanned"),
            research_atomic_task=lambda _: self.fail("research model was called"),
            propose_existing_file_edit=lambda _: self.fail("edit model was called"),
            propose_new_file=lambda _: self.fail("new-file model was called"),
        )

        result = create_developer_workflow(runtime, research_tools=[]).invoke(
            {"implementation_plan": ImplementationPlan(tasks=[])}
        )

        self.assertEqual(result["current_task_idx"], 0)
        self.assertEqual(
            result["developer_status"], DeveloperStatus.FAILED
        )
        self.assertEqual(
            result["developer_error_code"], DeveloperErrorCode.INVALID_PLAN
        )

    def test_rejects_duplicate_canonical_file_tasks_before_first_write(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "app.py"
            target.write_text("value = 1\n", encoding="utf-8", newline="")
            executor = DeveloperEditExecutor(WorkspaceEditor(root))
            plan = ImplementationPlan(
                tasks=[
                    ImplementationTask(
                        file_path="./workspace_repo/app.py",
                        logical_task="第一次修改",
                        atomic_tasks=[AtomicTask(atomic_task="改为 2")],
                    ),
                    ImplementationTask(
                        file_path="workspace_repo/app.py",
                        logical_task="重复修改",
                        atomic_tasks=[AtomicTask(atomic_task="改为 3")],
                    ),
                ]
            )
            runtime = DeveloperRuntime(
                edit_executor=lambda: executor,
                load_codebase_structure=lambda: self.fail("workspace was scanned"),
                research_atomic_task=lambda _: self.fail("research model was called"),
                propose_existing_file_edit=lambda _: self.fail("edit model was called"),
                propose_new_file=lambda _: self.fail("new-file model was called"),
            )

            result = create_developer_workflow(runtime, research_tools=[]).invoke(
                {"implementation_plan": plan}
            )

            self.assertEqual(result["developer_status"], DeveloperStatus.FAILED)
            self.assertEqual(
                result["developer_error_code"], DeveloperErrorCode.INVALID_PLAN
            )
            self.assertIsNone(result["last_edit_result"])
            self.assertEqual(target.read_text(encoding="utf-8"), "value = 1\n")

    def test_accepts_explicit_no_change_plan_without_calling_dependencies(self) -> None:
        runtime = DeveloperRuntime(
            edit_executor=lambda: self.fail("workspace was accessed"),
            load_codebase_structure=lambda: self.fail("workspace was scanned"),
            research_atomic_task=lambda _: self.fail("research model was called"),
            propose_existing_file_edit=lambda _: self.fail("edit model was called"),
            propose_new_file=lambda _: self.fail("new-file model was called"),
        )

        result = create_developer_workflow(runtime, research_tools=[]).invoke(
            {
                "implementation_plan": ImplementationPlan(
                    status=PlanStatus.NO_CHANGES,
                    no_change_reason="Requested behavior is already present.",
                    tasks=[],
                )
            }
        )

        self.assertEqual(result["developer_status"], DeveloperStatus.NO_CHANGES)
        self.assertIsNone(result["developer_error_code"])
        self.assertIsNone(result["last_edit_result"])

    def test_rejects_escaping_plan_path_before_model_call(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executor = DeveloperEditExecutor(WorkspaceEditor(root))
            runtime = DeveloperRuntime(
                edit_executor=lambda: executor,
                load_codebase_structure=lambda: self.fail("workspace was scanned"),
                research_atomic_task=lambda _: self.fail("research model was called"),
                propose_existing_file_edit=lambda _: self.fail("edit model was called"),
                propose_new_file=lambda _: self.fail("new-file model was called"),
            )

            result = create_developer_workflow(
                runtime, research_tools=[]
            ).invoke(
                {
                    "implementation_plan": implementation_plan(
                        "./workspace_repo/../secret.txt"
                    )
                }
            )

            self.assertEqual(result["current_task_idx"], 0)
            self.assertEqual(
                result["last_edit_result"].error_code,
                EditErrorCode.PATH_INVALID,
            )

    def test_creates_missing_file_through_graph(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executor = DeveloperEditExecutor(WorkspaceEditor(root))
            runtime = DeveloperRuntime(
                edit_executor=lambda: executor,
                load_codebase_structure=lambda: "empty workspace",
                research_atomic_task=lambda _: AIMessage(content="ready"),
                propose_existing_file_edit=lambda _: self.fail("edit model was called"),
                propose_new_file=lambda _: "value = 42\n",
            )

            result = create_developer_workflow(
                runtime, research_tools=[]
            ).invoke(
                {
                    "implementation_plan": implementation_plan(
                        "./workspace_repo/new.py"
                    )
                }
            )

            self.assertEqual(result["current_task_idx"], 1)
            self.assertEqual(result["last_edit_result"].status, EditStatus.APPLIED)
            self.assertEqual(
                (root / "new.py").read_text(encoding="utf-8"), "value = 42\n"
            )

    def test_stages_same_file_edits_in_memory_and_commits_once(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "app.py"
            target.write_text("value = 1\n", encoding="utf-8", newline="")
            executor = DeveloperEditExecutor(WorkspaceEditor(root))
            plan = ImplementationPlan(
                tasks=[
                    ImplementationTask(
                        file_path="./workspace_repo/app.py",
                        logical_task="连续更新",
                        atomic_tasks=[
                            AtomicTask(atomic_task="第一次更新"),
                            AtomicTask(atomic_task="第二次更新"),
                        ],
                    )
                ]
            )

            def propose(values):
                if values["task"] == "第一次更新":
                    self.assertEqual(values["file_content"], "value = 1\n")
                    return search_replace_block("value = 1", "value = 2")
                self.assertEqual(values["file_content"], "value = 2\n")
                self.assertEqual(target.read_text(encoding="utf-8"), "value = 1\n")
                return search_replace_block("value = 2", "value = 3")

            runtime = DeveloperRuntime(
                edit_executor=lambda: executor,
                load_codebase_structure=lambda: "app.py",
                research_atomic_task=lambda _: AIMessage(content="ready"),
                propose_existing_file_edit=propose,
                propose_new_file=lambda _: self.fail("new-file model was called"),
            )

            result = create_developer_workflow(runtime, research_tools=[]).invoke(
                {"implementation_plan": plan}
            )

            self.assertEqual(result["current_task_idx"], 1)
            self.assertEqual(target.read_text(encoding="utf-8"), "value = 3\n")
            self.assertEqual(
                result["last_edit_result"].task_ids,
                ("task-1.step-1", "task-1.step-2"),
            )

    def test_does_not_advance_when_final_transaction_is_noop(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "app.py"
            original = "value = 1\n"
            target.write_text(original, encoding="utf-8", newline="")
            executor = DeveloperEditExecutor(WorkspaceEditor(root))
            plan = ImplementationPlan(
                tasks=[
                    ImplementationTask(
                        file_path="workspace_repo/app.py",
                        logical_task="抵消连续更新",
                        atomic_tasks=[
                            AtomicTask(atomic_task="第一次更新"),
                            AtomicTask(atomic_task="第二次更新"),
                            AtomicTask(atomic_task="抵消更新"),
                        ],
                    )
                ]
            )

            def propose(values):
                replacements = {
                    "第一次更新": ("value = 1", "value = 2"),
                    "第二次更新": ("value = 2", "value = 3"),
                    "抵消更新": ("value = 3", "value = 1"),
                }
                old_text, new_text = replacements[values["task"]]
                return search_replace_block(old_text, new_text)

            runtime = DeveloperRuntime(
                edit_executor=lambda: executor,
                load_codebase_structure=lambda: "app.py",
                research_atomic_task=lambda _: AIMessage(content="ready"),
                propose_existing_file_edit=propose,
                propose_new_file=lambda _: self.fail("new-file model was called"),
            )

            result = create_developer_workflow(runtime, research_tools=[]).invoke(
                {"implementation_plan": plan}
            )

            self.assertEqual(result["current_task_idx"], 0)
            self.assertEqual(result["last_edit_result"].status, EditStatus.NOOP)
            self.assertEqual(result["developer_status"], DeveloperStatus.FAILED)
            self.assertEqual(
                result["last_edit_result"].task_ids,
                ("task-1.step-1", "task-1.step-2", "task-1.step-3"),
            )
            self.assertEqual(target.read_text(encoding="utf-8"), original)

    def test_rejects_entire_same_file_transaction_when_later_edit_fails(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "app.py"
            target.write_text("value = 1\n", encoding="utf-8", newline="")
            executor = DeveloperEditExecutor(WorkspaceEditor(root))
            plan = ImplementationPlan(
                tasks=[
                    ImplementationTask(
                        file_path="./workspace_repo/app.py",
                        logical_task="连续更新",
                        atomic_tasks=[
                            AtomicTask(atomic_task="第一次更新"),
                            AtomicTask(atomic_task="第二次失败"),
                        ],
                    )
                ]
            )

            def propose(values):
                if values["task"] == "第一次更新":
                    return search_replace_block("value = 1", "value = 2")
                self.assertEqual(values["file_content"], "value = 2\n")
                return search_replace_block("missing", "value = 3")

            runtime = DeveloperRuntime(
                edit_executor=lambda: executor,
                load_codebase_structure=lambda: "app.py",
                research_atomic_task=lambda _: AIMessage(content="ready"),
                propose_existing_file_edit=propose,
                propose_new_file=lambda _: self.fail("new-file model was called"),
            )

            result = create_developer_workflow(runtime, research_tools=[]).invoke(
                {"implementation_plan": plan}
            )

            self.assertEqual(result["developer_status"], DeveloperStatus.FAILED)
            self.assertEqual(
                result["last_edit_result"].error_code,
                EditErrorCode.MATCH_NOT_FOUND,
            )
            self.assertEqual(
                result["last_edit_result"].task_ids,
                ("task-1.step-1", "task-1.step-2"),
            )
            self.assertEqual(target.read_text(encoding="utf-8"), "value = 1\n")

    def test_local_correction_is_bounded_and_atomic(self):
        tmp_path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        target = tmp_path / "app.py"
        for limit, succeeds in ((1, True), (2, False)):
            target.write_text("return 41\n")
            def propose(values):
                self.assertEqual(target.read_text(), "return 41\n")
                feedback = values["verification_feedback"].get("local_edit")
                if feedback:
                    self.assertEqual(feedback["code"], "match_not_found")
                    self.assertIn("return 41", feedback["excerpt"])
                return search_replace_block("return 41" if feedback and succeeds else "missing", "return 42")

            runtime = DeveloperRuntime(
                lambda: DeveloperEditExecutor(WorkspaceEditor(tmp_path)), lambda: "app.py",
                lambda _: AIMessage("ready"), propose, propose, local_retry_limit=limit)
            graph = create_developer_workflow(runtime, research_tools=[])
            result = graph.invoke({"implementation_plan": implementation_plan()})
            self.assertEqual(result["last_edit_result"].status,
                             EditStatus.APPLIED if succeeds else EditStatus.REJECTED)
            self.assertEqual(target.read_text(), "return 42\n" if succeeds else "return 41\n")


    def test_local_correction_cannot_exceed_durable_budget(self):
        tmp_path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        from agent.runtime import ModelCallResult, UsageMeasurement, UsageStatus

        def measured(value):
            return ModelCallResult(value=value, usage=UsageMeasurement(
                UsageStatus.PARTIAL, 1, 1, 2, None, None), response_digest="d" * 64)

        target = tmp_path / "app.py"
        target.write_text("return 41\n")
        runtime = DeveloperRuntime(
            lambda: DeveloperEditExecutor(WorkspaceEditor(tmp_path)), lambda: "app.py",
            lambda _: measured(AIMessage("ready")),
            lambda _: measured(search_replace_block("missing", "return 42")),
            lambda _: None, local_retry_limit=2)
        graph = create_developer_workflow(runtime, research_tools=[],
            budget_boundary=DurableBudgetBoundary("retry", clock=lambda: 100.0),
            run_id="retry", task_id="task")
        result = graph.invoke({"implementation_plan": implementation_plan(),
            "budget": BudgetSnapshot.create(max_steps=3, max_cost_usd=None, deadline_at=200.0)})
        self.assertIsNotNone(result["runtime_error_code"])
        self.assertEqual(result["budget"].steps_used, 3)
        self.assertFalse(result["budget"].active)
        self.assertEqual(target.read_text(), "return 41\n")

    def test_research_loop_converges_to_editing_at_max_research_turns(self) -> None:
        from agent.runtime import ModelCallResult, UsageMeasurement, UsageStatus

        def measured(value):
            return ModelCallResult(
                value=value,
                usage=UsageMeasurement(
                    UsageStatus.PARTIAL, 1, 1, 2, None, None
                ),
                response_digest="e" * 64,
            )

        for use_budget in (False, True):
            with (
                self.subTest(use_budget=use_budget),
                tempfile.TemporaryDirectory() as directory,
            ):
                root = Path(directory).resolve()
                target = root / "app.py"
                target.write_text("value = 1\n", encoding="utf-8", newline="")
                research_calls = 0
                seen_edit_research = []

                def endless_research(_values):
                    nonlocal research_calls
                    research_calls += 1
                    msg = AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "name": "get_raw_file_content",
                                "args": {"file_path": "app.py"},
                                "id": f"call-{research_calls}",
                                "type": "tool_call",
                            }
                        ],
                    )
                    return measured(msg) if use_budget else msg

                def propose(values):
                    seen_edit_research.append(values["research"])
                    out = search_replace_block("value = 1", "value = 2")
                    return measured(out) if use_budget else out

                runtime = DeveloperRuntime(
                    edit_executor=lambda: DeveloperEditExecutor(
                        WorkspaceEditor(root)
                    ),
                    load_codebase_structure=lambda: "app.py",
                    research_atomic_task=endless_research,
                    propose_existing_file_edit=propose,
                    propose_new_file=lambda _: self.fail("unexpected create"),
                )
                self.assertEqual(
                    runtime.max_research_turns, DEFAULT_MAX_RESEARCH_TURNS
                )
                kwargs = {}
                state_input = {"implementation_plan": implementation_plan()}
                if use_budget:
                    kwargs["budget_boundary"] = DurableBudgetBoundary(
                        "bounded-research", clock=lambda: 100.0
                    )
                    kwargs["run_id"] = "bounded-research"
                    kwargs["task_id"] = "task-1"
                    state_input["budget"] = BudgetSnapshot.create(
                        max_steps=20, max_cost_usd=None, deadline_at=200.0
                    )
                with workspace_root_scope(root):
                    result = create_developer_workflow(
                        runtime,
                        research_tools=[get_raw_file_content],
                        **kwargs,
                    ).invoke(state_input)

                self.assertEqual(
                    result["developer_status"], DeveloperStatus.COMPLETED
                )
                self.assertEqual(research_calls, DEFAULT_MAX_RESEARCH_TURNS)
                self.assertEqual(target.read_text(encoding="utf-8"), "value = 2\n")
                self.assertEqual(len(seen_edit_research), 1)
                rendered_text = "\n".join(
                    str(m.content) for m in seen_edit_research[0]
                )
                self.assertIn("call-1", rendered_text)
                self.assertIn(f"call-{DEFAULT_MAX_RESEARCH_TURNS - 1}", rendered_text)
                self.assertNotIn(
                    f"call-{DEFAULT_MAX_RESEARCH_TURNS}", rendered_text
                )
                self.assertNotIn("INCOMPLETE TOOL EXCHANGE", rendered_text)
                if use_budget:
                    self.assertEqual(result["budget"].active, ())
                    # 6 research calls + 5 tool batches + 1 edit call = 12 steps.
                    self.assertEqual(
                        result["budget"].steps_used,
                        DEFAULT_MAX_RESEARCH_TURNS
                        + (DEFAULT_MAX_RESEARCH_TURNS - 1)
                        + 1,
                    )

        for invalid in (0, -1, True):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                create_developer_workflow(
                    DeveloperRuntime(
                        edit_executor=lambda: self.fail("unused"),
                        load_codebase_structure=lambda: "",
                        research_atomic_task=lambda _: AIMessage(content="ok"),
                        propose_existing_file_edit=lambda _: "",
                        propose_new_file=lambda _: "",
                        max_research_turns=invalid,
                    ),
                    research_tools=[],
                )

    def test_pseudo_tool_call_message_is_filtered_from_edit_research_context(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            target = root / "app.py"
            target.write_text("value = 1\n", encoding="utf-8", newline="")
            research_calls = 0
            observed_research = []

            def research(_values):
                nonlocal research_calls
                research_calls += 1
                if research_calls == 1:
                    return AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "name": "get_raw_file_content",
                                "args": {"file_path": "app.py"},
                                "id": "real-call-1",
                                "type": "tool_call",
                            }
                        ],
                    )
                return AIMessage(
                    content=(
                        "[UNTRUSTED TOOL CALL]\n"
                        "call_id: fake-call-99\n"
                        "tool_name: search_keyword_in_directory\n"
                        'arguments: {"directory": ".", "search_term": "value"}'
                    ),
                    tool_calls=[],
                )

            def propose(values):
                observed_research.append(values["research"])
                return search_replace_block("value = 1", "value = 2")

            runtime = DeveloperRuntime(
                edit_executor=lambda: DeveloperEditExecutor(WorkspaceEditor(root)),
                load_codebase_structure=lambda: "app.py",
                research_atomic_task=research,
                propose_existing_file_edit=propose,
                propose_new_file=lambda _: self.fail("unexpected create"),
            )
            with workspace_root_scope(root):
                result = create_developer_workflow(
                    runtime, research_tools=[get_raw_file_content]
                ).invoke({"implementation_plan": implementation_plan()})

            self.assertEqual(result["developer_status"], DeveloperStatus.COMPLETED)
            self.assertEqual(research_calls, 2)
            self.assertEqual(len(observed_research), 1)
            rendered = "\n".join(str(m.content) for m in observed_research[0])
            self.assertIn("real-call-1", rendered)
            self.assertIn("[UNTRUSTED EVIDENCE]", rendered)
            self.assertNotIn("fake-call-99", rendered)
            self.assertEqual(target.read_text(encoding="utf-8"), "value = 2\n")

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            target = root / "app.py"
            target.write_text("value = 1\n", encoding="utf-8", newline="")
            observed_only_pseudo = []

            def propose_only(values):
                observed_only_pseudo.append(values["research"])
                return search_replace_block("value = 1", "value = 2")

            runtime = DeveloperRuntime(
                edit_executor=lambda: DeveloperEditExecutor(WorkspaceEditor(root)),
                load_codebase_structure=lambda: "app.py",
                research_atomic_task=lambda _: AIMessage(
                    content="[UNTRUSTED TOOL CALL]\ncall_id: solo-fake",
                    tool_calls=[],
                ),
                propose_existing_file_edit=propose_only,
                propose_new_file=lambda _: self.fail("unexpected create"),
            )
            result = create_developer_workflow(
                runtime, research_tools=[]
            ).invoke({"implementation_plan": implementation_plan()})

            self.assertEqual(result["developer_status"], DeveloperStatus.COMPLETED)
            self.assertEqual(observed_only_pseudo, [[]])

    def test_local_edit_excerpt_centers_on_latest_target_read_or_search_window(
        self,
    ) -> None:
        head = "HEAD_MARKER = 0\n" + ("# head filler line\n" * 100)
        middle = "MID_READ_MARKER = 41\n" + ("# middle filler line\n" * 100)
        tail = "TAIL_SEARCH_MARKER = 99\n" + ("# tail filler line\n" * 20)
        full_text = head + middle + tail
        mid_byte_start = len(head.encode("utf-8"))
        mid_byte_end = mid_byte_start + len("MID_READ_MARKER = 41\n".encode("utf-8"))

        with self.subTest(mode="raw_read_offset"), tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            target = root / "app.py"
            target.write_text(full_text, encoding="utf-8", newline="")
            research_calls = 0
            excerpts: list[str] = []

            def research(_values):
                nonlocal research_calls
                research_calls += 1
                if research_calls == 1:
                    return AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "name": "get_raw_file_content",
                                "args": {
                                    "file_path": "app.py",
                                    "start_byte": mid_byte_start,
                                    "end_byte": mid_byte_end,
                                },
                                "id": "read-mid",
                                "type": "tool_call",
                            }
                        ],
                    )
                return AIMessage(content="ready")

            def propose(values):
                feedback = values["verification_feedback"].get("local_edit")
                if not feedback:
                    return search_replace_block("NON_EXISTENT", "x")
                excerpts.append(feedback["excerpt"])
                return search_replace_block(
                    "MID_READ_MARKER = 41", "MID_READ_MARKER = 42"
                )

            runtime = DeveloperRuntime(
                edit_executor=lambda: DeveloperEditExecutor(WorkspaceEditor(root)),
                load_codebase_structure=lambda: "app.py",
                research_atomic_task=research,
                propose_existing_file_edit=propose,
                propose_new_file=lambda _: self.fail("unexpected create"),
                local_retry_limit=1,
            )
            with workspace_root_scope(root):
                result = create_developer_workflow(
                    runtime, research_tools=[get_raw_file_content]
                ).invoke({"implementation_plan": implementation_plan()})

            self.assertEqual(result["developer_status"], DeveloperStatus.COMPLETED)
            self.assertEqual(len(excerpts), 1)
            self.assertLessEqual(len(excerpts[0]), 1200)
            self.assertIn("MID_READ_MARKER = 41", excerpts[0])
            self.assertNotIn("HEAD_MARKER = 0", excerpts[0])
            self.assertIn("MID_READ_MARKER = 42", target.read_text(encoding="utf-8"))

        with self.subTest(mode="search_hit_line"), tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            target = root / "app.py"
            target.write_text(full_text, encoding="utf-8", newline="")
            research_calls = 0
            excerpts = []

            def research(_values):
                nonlocal research_calls
                research_calls += 1
                if research_calls == 1:
                    return AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "name": "get_raw_file_content",
                                "args": {
                                    "file_path": "app.py",
                                    "start_byte": 0,
                                    "end_byte": 120,
                                },
                                "id": "read-head",
                                "type": "tool_call",
                            }
                        ],
                    )
                if research_calls == 2:
                    return AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "name": "search_keyword_in_directory",
                                "args": {
                                    "directory": ".",
                                    "search_term": "TAIL_SEARCH_MARKER",
                                },
                                "id": "search-tail",
                                "type": "tool_call",
                            }
                        ],
                    )
                return AIMessage(content="ready")

            def propose(values):
                feedback = values["verification_feedback"].get("local_edit")
                if not feedback:
                    return search_replace_block("NON_EXISTENT", "x")
                excerpts.append(feedback["excerpt"])
                return search_replace_block(
                    "TAIL_SEARCH_MARKER = 99", "TAIL_SEARCH_MARKER = 100"
                )

            runtime = DeveloperRuntime(
                edit_executor=lambda: DeveloperEditExecutor(WorkspaceEditor(root)),
                load_codebase_structure=lambda: "app.py",
                research_atomic_task=research,
                propose_existing_file_edit=propose,
                propose_new_file=lambda _: self.fail("unexpected create"),
                local_retry_limit=1,
            )
            with workspace_root_scope(root):
                result = create_developer_workflow(
                    runtime,
                    research_tools=[
                        get_raw_file_content,
                        search_keyword_in_directory,
                    ],
                ).invoke({"implementation_plan": implementation_plan()})

            self.assertEqual(result["developer_status"], DeveloperStatus.COMPLETED)
            self.assertEqual(len(excerpts), 1)
            self.assertLessEqual(len(excerpts[0]), 1200)
            self.assertIn("TAIL_SEARCH_MARKER = 99", excerpts[0])
            self.assertNotIn("HEAD_MARKER = 0", excerpts[0])
            self.assertIn("TAIL_SEARCH_MARKER = 100", target.read_text(encoding="utf-8"))

        with self.subTest(mode="fallback_to_head"), tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / "app.py").write_text(full_text, encoding="utf-8", newline="")
            (root / "other.py").write_text("OTHER = 1\n", encoding="utf-8", newline="")
            research_calls = 0
            excerpts = []

            def research(_values):
                nonlocal research_calls
                research_calls += 1
                if research_calls == 1:
                    return AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "name": "get_raw_file_content",
                                "args": {"file_path": "other.py"},
                                "id": "read-other",
                                "type": "tool_call",
                            }
                        ],
                    )
                return AIMessage(content="ready")

            def propose(values):
                feedback = values["verification_feedback"].get("local_edit")
                if not feedback:
                    return search_replace_block("NON_EXISTENT", "x")
                excerpts.append(feedback["excerpt"])
                return search_replace_block("HEAD_MARKER = 0", "HEAD_MARKER = 1")

            runtime = DeveloperRuntime(
                edit_executor=lambda: DeveloperEditExecutor(WorkspaceEditor(root)),
                load_codebase_structure=lambda: "app.py\nother.py",
                research_atomic_task=research,
                propose_existing_file_edit=propose,
                propose_new_file=lambda _: self.fail("unexpected create"),
                local_retry_limit=1,
            )
            with workspace_root_scope(root):
                result = create_developer_workflow(
                    runtime, research_tools=[get_raw_file_content]
                ).invoke({"implementation_plan": implementation_plan()})

            self.assertEqual(result["developer_status"], DeveloperStatus.COMPLETED)
            self.assertEqual(len(excerpts), 1)
            self.assertEqual(excerpts[0], full_text[:1200])

    def test_developer_prompts_render_without_contradictory_research_instructions(
        self,
    ) -> None:
        for path in (
            "agent/developer/prompts/create_diff_prompt.md",
            "agent/developer/prompts/implement_new_file.md",
        ):
            template = markdown_to_prompt_template(path)
            messages = template.format_messages(
                task="update function",
                research=[],
                additional_context="",
                file_content="x = 1\n",
                file_path="app.py",
                verification_feedback={},
            )
            rendered = "\n".join(str(m.content) for m in messages)
            self.assertNotIn("First conduct the research", rendered)
            self.assertNotIn("Your job is\n", rendered)
            self.assertIn("[UNTRUSTED TOOL CALL]", rendered)

        research_template = markdown_to_prompt_template(
            "agent/developer/prompts/get_clear_implementation_plan.md"
        )
        research_messages = research_template.format_messages(
            development_task="update function",
            target_file="app.py",
            file_content="x = 1\n",
            codebase_structure="app.py",
            additional_context="",
            atomic_implementation_research=[],
        )
        rendered_research = "\n".join(str(m.content) for m in research_messages)
        self.assertIn("[UNTRUSTED TOOL CALL]", rendered_research)

    def test_default_run_config_v7_semantic_config_digest_unchanged(self) -> None:
        from pydantic import SecretStr

        from agent.architect.runtime import default_architect_runtime
        from agent.runtime import ModelRetryPolicy

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = root / "workspace"
            runtime_root = root / "runtime"
            workspace.mkdir()
            config = RunConfig(
                workspace_root=workspace,
                runtime_root=runtime_root,
                model=ModelSettings(
                    provider="deepseek",
                    model="deepseek-v4-flash",
                    base_url="https://api.deepseek.com/",
                    api_key=SecretStr("secret-one"),
                ),
                model_max_output_tokens=4096,
                verification_specs=(
                    VerificationSpec(
                        name="unit",
                        argv=("python", "-m", "unittest"),
                        cwd=".",
                        timeout_seconds=30,
                        max_output_bytes=4096,
                    ),
                    VerificationSpec(
                        name="compile",
                        argv=("python", "-m", "compileall"),
                        cwd=".",
                        timeout_seconds=30,
                        max_output_bytes=4096,
                    ),
                ),
                timeout_seconds=900.0,
                max_steps=40,
                max_cost_usd=Decimal("2.50"),
                model_request_timeout_seconds=45.0,
                model_retry_policy=ModelRetryPolicy(max_attempts=1),
                pricing=TokenPricing(
                    input_cost_per_million_tokens=Decimal("0.25"),
                    output_cost_per_million_tokens=Decimal("0.50"),
                    source="deepseek-2026-09-15",
                ),
            )
            self.assertEqual(
                semantic_config_digest(config),
                "a46a98fdac455c473936eeef26b1b5bf44b5873a37256042833f26f071f4c2ba",
            )
            architect = default_architect_runtime()
            developer = default_developer_runtime()
            self.assertEqual(DEFAULT_MAX_RESEARCH_TURNS, 6)
            self.assertEqual(
                developer.max_research_turns, DEFAULT_MAX_RESEARCH_TURNS
            )
            self.assertEqual(
                bind_graph_runtimes(config, architect, developer),
                (architect, developer),
            )

    def test_malformed_and_unexecuted_ai_tool_call_metadata_stripped_from_edit_payload(
        self,
    ) -> None:
        import httpx
        from langchain_core.messages import ToolMessage
        from langchain_deepseek import ChatDeepSeek
        from pydantic import SecretStr

        from agent.developer.workflow_support import sanitize_research_messages
        from agent.evaluation.repository_runtime import build_repository_runtimes

        bad_invalid_call = {
            "name": "get_raw_file_content",
            "args": "{",
            "id": "bad",
            "error": "invalid json",
        }
        raw_provider_tool_calls = [
            {
                "id": "bad",
                "type": "function",
                "function": {
                    "name": "get_raw_file_content",
                    "arguments": "{",
                },
            }
        ]

        def assert_no_assistant_tool_calls(messages) -> None:
            for message in messages:
                if getattr(message, "type", None) != "ai":
                    continue
                self.assertFalse(getattr(message, "tool_calls", None))
                self.assertFalse(getattr(message, "invalid_tool_calls", None))
                additional = getattr(message, "additional_kwargs", None) or {}
                self.assertNotIn("tool_calls", additional)
                self.assertNotIn("function_call", additional)

        with (
            self.subTest(case="empty_invalid_dropped_and_deepseek_payload_clean"),
            tempfile.TemporaryDirectory() as directory,
        ):
            root = Path(directory).resolve()
            prefix = "# head filler line\n" * 160
            target_line = "TARGET_VALUE = 41\n"
            suffix = "# tail filler line\n" * 80
            source = prefix + target_line + suffix
            target_offset = len(prefix.encode("utf-8"))
            target = root / "app.py"
            target.write_text(source, encoding="utf-8", newline="")

            sent_payloads: list[dict] = []

            def handler(request: httpx.Request) -> httpx.Response:
                body = json.loads(request.content.decode("utf-8"))
                sent_payloads.append(body)
                return httpx.Response(
                    200,
                    json={
                        "id": "chatcmpl-test",
                        "object": "chat.completion",
                        "created": 1700000000,
                        "model": "deepseek-v4-flash",
                        "choices": [
                            {
                                "index": 0,
                                "message": {
                                    "role": "assistant",
                                    "content": search_replace_block(
                                        "TARGET_VALUE = 41",
                                        "TARGET_VALUE = 42",
                                    ),
                                },
                                "finish_reason": "stop",
                            }
                        ],
                        "usage": {
                            "prompt_tokens": 10,
                            "completion_tokens": 10,
                            "total_tokens": 20,
                        },
                    },
                )

            http_client = httpx.Client(
                transport=httpx.MockTransport(handler),
                trust_env=False,
            )
            self.addCleanup(http_client.close)

            settings = ModelSettings(
                provider="deepseek",
                model="deepseek-v4-flash",
                base_url="https://api.deepseek.com",
                api_key=SecretStr("sk-test-offline"),
            )
            repo_runtimes = build_repository_runtimes(
                settings,
                root,
                model_factory=lambda s, **kw: ChatDeepSeek(
                    model=s.model,
                    base_url=s.base_url,
                    api_key=s.api_key,
                    max_tokens=kw["max_output_tokens"],
                    timeout=kw["request_timeout_seconds"],
                    max_retries=kw["max_retries"],
                    http_client=http_client,
                ),
            )

            research_calls = 0
            observed_research: list[list] = []

            def research(_values):
                nonlocal research_calls
                research_calls += 1
                if research_calls == 1:
                    return AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "name": "get_raw_file_content",
                                "args": {
                                    "file_path": "app.py",
                                    "start_byte": target_offset,
                                    "end_byte": target_offset + 128,
                                },
                                "id": "real-read-1",
                                "type": "tool_call",
                            }
                        ],
                    )
                return AIMessage(
                    content="",
                    tool_calls=[],
                    invalid_tool_calls=[bad_invalid_call],
                    additional_kwargs={"tool_calls": raw_provider_tool_calls},
                    response_metadata={"finish_reason": "tool_calls"},
                )

            def propose(values):
                observed_research.append(values["research"])
                assert_no_assistant_tool_calls(values["research"])
                model_result = repo_runtimes.developer.propose_existing_file_edit(
                    values
                )
                self.assertIsNone(model_result.error_code, model_result)
                return model_result.value

            runtime = DeveloperRuntime(
                edit_executor=lambda: DeveloperEditExecutor(WorkspaceEditor(root)),
                load_codebase_structure=lambda: "app.py",
                research_atomic_task=research,
                propose_existing_file_edit=propose,
                propose_new_file=lambda _: self.fail("unexpected create"),
            )
            with workspace_root_scope(root):
                result = create_developer_workflow(
                    runtime, research_tools=[get_raw_file_content]
                ).invoke({"implementation_plan": implementation_plan()})

            self.assertEqual(result["developer_status"], DeveloperStatus.COMPLETED)
            self.assertEqual(research_calls, 2)
            self.assertEqual(len(observed_research), 1)
            self.assertEqual(len(sent_payloads), 1)

            rendered_text = "\n".join(
                str(m.content) for m in observed_research[0]
            )
            self.assertIn("real-read-1", rendered_text)
            self.assertIn("[UNTRUSTED EVIDENCE]", rendered_text)
            self.assertNotIn('"id": "bad"', rendered_text)

            payload_messages = sent_payloads[0]["messages"]
            for payload_msg in payload_messages:
                self.assertNotIn("tool_calls", payload_msg)
                self.assertNotIn("function_call", payload_msg)
            joined_payload = "\n".join(
                str(m.get("content", "")) for m in payload_messages
            )
            # Slice 1 repository_runtime still extracts the target window from paired research.
            self.assertIn(f"range={target_offset}:", joined_payload)
            self.assertIn("TARGET_VALUE = 41", joined_payload)
            self.assertIn("TARGET_VALUE = 42", target.read_text(encoding="utf-8"))

        with (
            self.subTest(case="text_rebuilt_clean_and_pseudo_dropped"),
            tempfile.TemporaryDirectory() as directory,
        ):
            root = Path(directory).resolve()
            target = root / "app.py"
            target.write_text("value = 1\n", encoding="utf-8", newline="")
            chat_model = ChatDeepSeek(
                model="deepseek-v4-flash",
                api_key="sk-test-offline",
            )
            edit_prompt = markdown_to_prompt_template(
                "agent/developer/prompts/create_diff_prompt.md"
            )

            for content, expect_kept in (
                ("Update value from 1 to 2.", True),
                ("[UNTRUSTED TOOL CALL]\ncall_id: bad", False),
            ):
                observed: list[list] = []
                runtime = DeveloperRuntime(
                    edit_executor=lambda: DeveloperEditExecutor(
                        WorkspaceEditor(root)
                    ),
                    load_codebase_structure=lambda: "app.py",
                    research_atomic_task=lambda _, text=content: AIMessage(
                        content=text,
                        tool_calls=[],
                        invalid_tool_calls=[bad_invalid_call],
                        additional_kwargs={"tool_calls": raw_provider_tool_calls},
                        response_metadata={"finish_reason": "tool_calls"},
                    ),
                    propose_existing_file_edit=lambda values, obs=observed: (
                        obs.append(values["research"])
                        or search_replace_block("value = 1", "value = 2")
                    ),
                    propose_new_file=lambda _: self.fail("unexpected create"),
                )
                target.write_text("value = 1\n", encoding="utf-8", newline="")
                result = create_developer_workflow(
                    runtime, research_tools=[]
                ).invoke({"implementation_plan": implementation_plan()})

                self.assertEqual(
                    result["developer_status"], DeveloperStatus.COMPLETED
                )
                self.assertEqual(len(observed), 1)
                research_msgs = observed[0]
                assert_no_assistant_tool_calls(research_msgs)
                if expect_kept:
                    self.assertEqual(len(research_msgs), 1)
                    self.assertEqual(
                        research_msgs[0].content, "Update value from 1 to 2."
                    )
                    self.assertEqual(research_msgs[0].response_metadata, {})
                else:
                    self.assertEqual(research_msgs, [])

                formatted = edit_prompt.format_messages(
                    task="update value",
                    research=research_msgs,
                    additional_context="",
                    file_content="value = 1\n",
                    file_path="app.py",
                    verification_feedback={},
                )
                payload = chat_model._get_request_payload(formatted)
                for msg in payload["messages"]:
                    self.assertNotIn("tool_calls", msg)
                    self.assertNotIn("function_call", msg)

        with self.subTest(case="mid_history_unpaired_tool_calls_cleaned"):
            paired_call = {
                "name": "get_raw_file_content",
                "args": {"file_path": "app.py"},
                "id": "paired-1",
                "type": "tool_call",
            }
            unpaired_call = {
                "name": "get_raw_file_content",
                "args": {"file_path": "other.py"},
                "id": "unpaired-2",
                "type": "tool_call",
            }
            history = [
                AIMessage(content="keep this note", tool_calls=[unpaired_call]),
                AIMessage(
                    content="",
                    tool_calls=[paired_call],
                    invalid_tool_calls=[bad_invalid_call],
                    additional_kwargs={"tool_calls": raw_provider_tool_calls},
                ),
                ToolMessage(
                    content='{"ok": true, "path": "app.py"}',
                    name="get_raw_file_content",
                    tool_call_id="paired-1",
                ),
                AIMessage(
                    content="",
                    tool_calls=[],
                    additional_kwargs={"tool_calls": []},
                ),
            ]
            sanitized = sanitize_research_messages(
                history, drop_unexecuted_tool_calls=True
            )
            self.assertEqual(len(sanitized), 3)
            self.assertEqual(sanitized[0].content, "keep this note")
            self.assertEqual(sanitized[0].tool_calls, [])
            self.assertEqual(sanitized[1].tool_calls, [paired_call])
            self.assertEqual(sanitized[1].invalid_tool_calls, [])
            self.assertEqual(sanitized[1].additional_kwargs, {})
            self.assertEqual(sanitized[2].tool_call_id, "paired-1")


if __name__ == "__main__":
    unittest.main()
