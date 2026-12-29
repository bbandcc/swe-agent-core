"""Offline Developer routing, transaction and retry boundaries."""
from pathlib import Path
import tempfile
import unittest

from langchain_core.messages import AIMessage

from agent.developer.editing import DeveloperEditExecutor
from agent.developer.graph import DeveloperRuntime, create_developer_workflow
from agent.developer.state import DeveloperStatus
from agent.editing import EditStatus, WorkspaceEditor
from agent.verification import VerificationSpec, VerificationCheckStatus
from tests.developer.test_workflow import implementation_plan, search_replace_block as block
from tests.verification._fixture_support import fixture_graph
from tests.verification.test_workflow import _SequenceRunner


class EditBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.target = self.root / "app.py"
        self.target.write_bytes(b"x")
        self.plan = implementation_plan()

    def developer(self, propose, *, requests=None, research=None, tools=(), **limits):
        def edit(values):
            nonlocal requests
            if requests is not None:
                self.assertGreater(requests, 0)
                requests -= 1
            return propose(values)

        runtime = DeveloperRuntime(
            lambda: DeveloperEditExecutor(WorkspaceEditor(self.root)), lambda: "app.py",
            research or (lambda _: AIMessage("ready")), edit, edit,
            remaining_model_requests=None if requests is None else lambda: requests, **limits)
        return create_developer_workflow(runtime, research_tools=list(tools))

    def test_reserve_edits_across_steps_and_files_then_verify_partial_plan(self):
        self.plan.tasks[0].atomic_tasks.extend(implementation_plan().tasks[0].atomic_tasks)
        self.plan.tasks.extend(implementation_plan("other.py").tasks)
        for count in (3, 2, 1, 0):
            with self.subTest(count=count):
                self.target.write_bytes(b"x")
                other = self.root / "other.py"
                other.write_bytes(b"x")
                outputs = iter([block("x", "y"), block("y", "z"), block("x", "y")])
                developer = self.developer(lambda _: next(outputs), requests=count,
                    research=lambda _: self.fail("spent an edit reservation on research"))
                result = fixture_graph(fixture_root=self.root,
                    fixture_versions={"app.py": (b"z",), "other.py": (b"y",)},
                    architect=lambda _: {"implementation_plan": self.plan}, developer=developer,
                    verification_specs=(VerificationSpec("check", ("pytest", "--junitxml=report.xml")),),
                    verification_runner=_SequenceRunner(VerificationCheckStatus.PASS,
                                                        VerificationCheckStatus.PASS)).compile().invoke({})
                self.assertEqual(result["post_verification"][0].status, VerificationCheckStatus.PASS)
                self.assertEqual(result["developer_status"],
                                 DeveloperStatus.COMPLETED if count == 3 else DeveloperStatus.FAILED)
                if count != 3:
                    self.assertFalse(result["acceptance"].accepted)
                self.assertEqual(self.target.read_bytes(), b"z" if count >= 2 else b"x")
                self.assertEqual(other.read_bytes(), b"y" if count == 3 else b"x")

    def test_no_retry_after_last_request(self):
        for output in ("bad", block("missing", "z"), block("x", "x")):
            with self.subTest(output=output):
                graph = self.developer(lambda _: output, requests=1, local_retry_limit=2,
                                       format_retry_limit=1)
                result = graph.invoke({"implementation_plan": self.plan})
                self.assertEqual(result["developer_status"], DeveloperStatus.FAILED)
                self.assertEqual(self.target.read_bytes(), b"x")

    def test_later_noop_cannot_hide_external_change(self):
        self.plan.tasks[0].atomic_tasks.extend(implementation_plan().tasks[0].atomic_tasks)

        def propose(values):
            if values["file_content"] == "y":
                self.target.write_bytes(b"external")
            return block(values["file_content"], "y")

        result = self.developer(propose).invoke({"implementation_plan": self.plan})
        self.assertEqual(result["last_edit_result"].error_code.value, "hash_mismatch")
        self.assertEqual(result["last_edit_result"].task_ids, ("task-1.step-1", "task-1.step-2"))
        self.assertEqual(self.target.read_bytes(), b"external")

    def test_noop_discards_all_stages_in_current_file(self):
        self.plan.tasks[0].atomic_tasks.extend(implementation_plan().tasks[0].atomic_tasks)
        for limit in (0, 1):
            with self.subTest(limit=limit):
                self.target.write_bytes(b"x")
                graph = self.developer(lambda v: block(v["file_content"], "y"), local_retry_limit=limit)
                result = graph.invoke({"implementation_plan": self.plan})
                self.assertEqual(result["developer_status"], DeveloperStatus.FAILED)
                self.assertEqual(result["last_edit_result"].status, EditStatus.NOOP)
                self.assertEqual(result["current_task_idx"], 0)
                self.assertEqual(self.target.read_bytes(), b"x")

    def test_edit_example_is_one_unfenced_lf_block(self):
        from agent.developer.editing import extract_search_replace_old_text

        prompt = (Path(__file__).resolve().parents[2] /
                  "agent/developer/prompts/create_diff_prompt.md").read_bytes()
        example = prompt.split(b"Example (format only):\n")[-1]
        self.assertNotIn(b"\r", example)
        self.assertEqual(extract_search_replace_old_text(example.decode()), "value = 1")

    def test_retry_subcodes_guide_both_retry_policies(self):
        for limits in (dict(format_retry_limit=1), dict(local_retry_limit=1)):
            for bad, code, hint in (("~~~bad", "markdown_fence", "fence"),
                                    ("plain", "missing_markers", "<<<<<<< SEARCH"),
                                    (block("x", "y") * 2 + "\n" + block("x", "y"),
                                     "multiple_blocks", "one block")):
                with self.subTest(limits=limits, code=code):
                    self.target.write_bytes(b"x")
                    def propose(values):
                        feedback = values["verification_feedback"].get("local_edit")
                        if not feedback:
                            return bad
                        self.assertEqual(feedback["parse_subcode"], code)
                        self.assertIn(hint, feedback["message"])
                        return block("x", "y")
                    self.developer(propose, **limits).invoke({"implementation_plan": self.plan})
                    self.assertEqual(self.target.read_bytes(), b"y")

    def test_missing_match_uses_unique_search_line_near_file_end(self):
        self.target.write_bytes(b"same\r\n" * 1000 + b"def unique():\r\n    return 1\r\n")
        def propose(values):
            feedback = values["verification_feedback"].get("local_edit")
            if not feedback:
                return block("same\ndef unique():\n    return 9", "pass")
            self.assertIn("def unique():\r\n    return 1", feedback["excerpt"])
            self.assertLessEqual(len(feedback["excerpt"]), 1200)
            return block("return 1", "return 2")
        self.developer(propose, local_retry_limit=1).invoke({"implementation_plan": self.plan})
        self.assertTrue(self.target.read_bytes().endswith(b"return 2\r\n"))

    def test_edit_tool_pair_is_one_untrusted_human_turn(self):
        from agent.tools.codemap import get_raw_file_content
        from agent.workspace import workspace_root_scope

        def research(values):
            if values["atomic_implementation_research"]:
                return AIMessage("ready")
            return AIMessage("", tool_calls=[dict(name="get_raw_file_content",
                args={"file_path": "app.py"}, id="read")])

        def propose(values):
            pair, ready = values["research"]
            self.assertEqual(pair.type, "human")
            self.assertIn("[UNTRUSTED TOOL CALL]", pair.content)
            self.assertIn("[UNTRUSTED EVIDENCE]", pair.content)
            self.assertEqual(ready.content, "ready")
            return block("x", "y")

        with workspace_root_scope(self.root):
            self.developer(propose, research=research, tools=[get_raw_file_content]).invoke(
                {"implementation_plan": self.plan})
        self.assertEqual(self.target.read_bytes(), b"y")
