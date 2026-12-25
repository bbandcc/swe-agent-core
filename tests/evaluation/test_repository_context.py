"""Bounded unhinted observations through public tool and projection seams."""
from pathlib import Path
import hashlib
import json
import tempfile
import unittest


class RepositoryContextTests(unittest.TestCase):
    def assert_located_page(self, page, source, *, start_byte, start_line):
        from agent.evaluation.repository_context import OBSERVATION_BYTES

        self.assertTrue(page["ok"], page)
        serialized = json.dumps(page, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.assertLessEqual(len(serialized), OBSERVATION_BYTES)
        content = page["content"].encode("utf-8")
        self.assertTrue(content)
        end_byte = start_byte + len(content)
        self.assertEqual(page["range"], dict(start_byte=start_byte, end_byte=end_byte,
            start_line=start_line, end_line=start_line + len(content.decode("utf-8").splitlines()) - 1,
            total_bytes=len(source)))
        self.assertEqual(content, source[start_byte:end_byte])
        self.assertEqual(page["content_hash"], hashlib.sha256(content).hexdigest())
        self.assertEqual(page["truncated"], end_byte < len(source))

    def test_locators_reject_conflicts_and_invalid_types_before_reading(self):
        from agent.evaluation.repository_context import repository_raw_file
        cases = [{"start_line": value} for value in (False, True, 0, -2, "1", 1.0, [])]
        cases += [{"symbol_name": value} for value in ("", "  ", 1, True, {})]
        cases += [{"start_line": 1, "symbol_name": "mask"}]
        for field in ("start_byte", "end_byte"):
            cases.extend({field: value} for value in (False, True, "0", 1.0))
        for locator in ({"start_line": 1}, {"symbol_name": "mask"}):
            for field in ("start_byte", "end_byte"):
                cases.extend({**locator, field: value} for value in (0, 1, False, "0"))
        for args in cases:
            with self.subTest(args=args):
                result = repository_raw_file.invoke({"file_path": "absent.py", **args})
                self.assertEqual((result["path"], result["error_code"]), (None, "repository_read_range"))

    def test_oversized_symbol_name_is_bounded_in_working_view(self):
        from agent.editing import EditOperation, EditProposal, WorkspaceEditor
        from agent.evaluation.repository_context import repository_raw_file
        from agent.workspace import workspace_root_scope

        name = "界" * 4096
        definition = f"def {name}(): pass"
        with tempfile.TemporaryDirectory() as directory, workspace_root_scope(directory):
            path = Path(directory, "a.py")
            original = b"# header\nplaceholder = 1\n"
            path.write_bytes(original)
            editor = WorkspaceEditor(directory)
            transaction = editor.begin("a.py").transaction
            staged = editor.stage(transaction, EditProposal(task_id="task.long_symbol", path="a.py",
                operation=EditOperation.EDIT, old_text="placeholder = 1", new_text=definition,
                base_hash=transaction.base_hash))
            self.assertTrue(staged.ok)
            source = f"# header\n{definition}\n".encode("utf-8")
            page = repository_raw_file.invoke({"file_path": "a.py", "symbol_name": name,
                "state": {"current_file_transaction": staged.transaction}})
            self.assert_located_page(page, source, start_byte=len(b"# header\n"), start_line=2)
            self.assertEqual(page["view"], "working")
            self.assertTrue(page["matched_symbol_truncated"])
            self.assertTrue(name.startswith(page["matched_symbol"]))
            self.assertGreater(len(page["matched_symbol"]), 0)
            self.assertLessEqual(len(page["matched_symbol"].encode("utf-8")), 128)
            self.assertEqual(path.read_bytes(), original)

    def test_graph_first_line_budgets_the_serialized_page(self):
        from agent.evaluation.repository_context import repository_raw_file
        from agent.workspace import workspace_root_scope

        root = Path(__file__).resolve().parents[2]
        relative = "agent/developer/graph.py"
        with workspace_root_scope(root):
            source = (root / relative).read_bytes()
            page = repository_raw_file.invoke({"file_path": relative, "start_line": 1})
        self.assert_located_page(page, source, start_byte=0, start_line=1)
        self.assertTrue(page["truncated"])

    def test_many_candidates_bound_entire_json_and_truncated_index_never_claims_unique(self):
        from agent.evaluation.repository_context import repository_raw_file
        from agent.workspace import workspace_root_scope
        with tempfile.TemporaryDirectory() as directory, workspace_root_scope(directory):
            path = Path(directory, "a.py")
            path.write_bytes("".join(f"class 类{i}:\n    def f(self): pass\n" for i in range(40)).encode())
            args = {"file_path": "a.py", "symbol_name": "f"}
            result = repository_raw_file.invoke(args)
            self.assertLessEqual(len(json.dumps(result).encode()), 2048)
            self.assertEqual(result["error_code"], "ambiguous_symbol")
            self.assertTrue(result["truncated"])
            self.assertGreater(len(result["candidates"]), 0)
            self.assertEqual(len(result["candidates"]) + result["omitted_items"], 40)
            path.write_bytes(b"def f(): pass\n" + b"def g(): pass\n" * 1100 + b"def f(): pass\n")
            self.assertEqual(repository_raw_file.invoke(args)["error_code"], "symbol_index_truncated")

    def test_locators_share_read_denials_and_unsupported_language_failure(self):
        from agent.evaluation.repository_context import repository_raw_file
        from agent.workspace import WorkspaceAccessPolicy, workspace_root_scope
        with tempfile.TemporaryDirectory() as directory, workspace_root_scope(directory,
                access_policy=WorkspaceAccessPolicy(hidden_paths=("hidden.py",))):
            hidden = Path(directory, "hidden.py")
            hidden.write_bytes(b"def secret(): pass\n")
            Path(directory, "alias.py").hardlink_to(hidden)
            for path in ("hidden.py", "alias.py", "../outside.py"):
                for locator in ({"start_line": 1}, {"symbol_name": "secret"}):
                    result = repository_raw_file.invoke({"file_path": path, **locator})
                    self.assertFalse(result["ok"])
                    self.assertNotIn("secret", json.dumps(result))
                    self.assertNotIn("hidden", json.dumps(result))
            Path(directory, "a.txt").write_bytes(b"secret")
            result = repository_raw_file.invoke({"file_path": "a.txt", "symbol_name": "secret"})
            self.assertEqual(result["error_code"], "unsupported_file_type")
            self.assertNotIn("secret", json.dumps(result))

    def test_symbol_page_and_qualified_lookup_beyond_default_s4_listing(self):
        from agent.evaluation.repository_context import repository_raw_file
        from agent.workspace import workspace_root_scope
        with tempfile.TemporaryDirectory() as directory, workspace_root_scope(directory):
            prefix = "".join(f"def f{i}(): pass\n" for i in range(150)) + "# 界\n" * 12000
            source = (prefix + "class A:\n    def header(self): pass\nclass B:\n"
                      "    def header(self): pass\ndef mask():\n    return '" + "a" * 2200 + "'\n").encode()
            Path(directory, "a.py").write_bytes(source)
            def read(name):
                return repository_raw_file.invoke({"file_path": "a.py", "symbol_name": name})
            page = read("mask")
            start = source.index(b"def mask")
            self.assert_located_page(page, source, start_byte=start, start_line=12155)
            self.assertEqual(page["range"]["end_line"], 12156)
            self.assertTrue(page["truncated"])
            self.assertTrue(read("B")["content"].startswith("class B:"))
            ambiguous = read("header")
            self.assertFalse(ambiguous["ok"])
            self.assertEqual(ambiguous["error_code"], "ambiguous_symbol")
            self.assertFalse(ambiguous["truncated"])
            self.assertEqual(ambiguous["candidates"], [
                dict(qualified_symbol=f"{name}.header", kind="method", start_line=line, end_line=line,
                     start_byte=offset, end_byte=source.index(b"\n", offset))
                for name, line, offset in (("A", 12152, source.index(b"def header")),
                                           ("B", 12154, source.rindex(b"def header")))])
            chosen = read("B.header")
            self.assertEqual(chosen["matched_symbol"], "B.header")
            self.assertEqual(chosen["range"]["start_byte"], source.rindex(b"def header"))
            self.assertEqual(read("absent")["error_code"], "definition_not_found")

    def test_line_locator_counts_utf8_crlf_across_pages_and_rejects_past_eof(self):
        from agent.evaluation.repository_context import repository_raw_file
        from agent.workspace import workspace_root_scope
        with tempfile.TemporaryDirectory() as directory, workspace_root_scope(directory):
            prefix = b"#" * 32767 + b"\r\n" + "# 界\r\n".encode() * 521
            target = "value = '中'\r\n# end\r\n".encode()
            Path(directory, "a.py").write_bytes(prefix + target)
            page = repository_raw_file.invoke({"file_path": "a.py", "start_line": 523})
            self.assertEqual(page["range"], dict(start_byte=len(prefix), end_byte=len(prefix + target),
                total_bytes=len(prefix + target), start_line=523, end_line=524))
            self.assertEqual(page["content"].encode(), target)
            failure = repository_raw_file.invoke({"file_path": "a.py", "start_line": 525})
            self.assertEqual((failure["path"], failure["error_code"]), ("a.py", "invalid_range"))

    def test_raw_read_has_utf8_byte_bound_and_explicit_incomplete_metadata(self):
        from agent.evaluation.repository_context import repository_raw_file
        from agent.workspace import workspace_root_scope
        with tempfile.TemporaryDirectory() as directory, workspace_root_scope(directory):
            Path(directory, "a.py").write_bytes(("中" * 1000).encode())
            result = repository_raw_file.invoke({"file_path": "a.py"})
            self.assertTrue(result["ok"], result)
            self.assertLessEqual(len(result["content"].encode()), 2048)
            self.assertTrue(result["truncated"])
            self.assertIsNone(result["continuation"])
            self.assertEqual(result["range"]["end_byte"], len(result["content"].encode()))
            Path(directory, "a.py").write_bytes(b"a" * 3000)
            result = repository_raw_file.invoke({"file_path": "a.py", "start_byte": 0, "end_byte": 2048})
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["content"], "a" * 2048)

    def test_permissions_escape_range_and_cursor_fail_closed(self):
        from agent.evaluation.repository_context import repository_raw_file, repository_search, repository_tree
        from agent.workspace import workspace_root_scope, WorkspaceAccessPolicy
        with tempfile.TemporaryDirectory() as directory, workspace_root_scope(directory,
                access_policy=WorkspaceAccessPolicy(hidden_paths=("private",))):
            Path(directory, "private").mkdir()
            Path(directory, "private/key.py").write_bytes(b"secret = 1\n")
            for path in ("../outside", "private/key.py"):
                result = repository_raw_file.invoke({"file_path": path})
                self.assertFalse(result["ok"], result)
                self.assertNotIn("content", result)
            self.assertFalse(repository_raw_file.invoke({"file_path": "any", "end_byte": 2049})["ok"])
            for reader, args in ((repository_raw_file, {"file_path": "any"}),
                                 (repository_search, {"directory": ".", "search_term": "secret"}),
                                 (repository_tree, {})):
                result = reader.invoke({**args, "cursor": "old-page"})
                self.assertEqual(result["error_code"], "repository_cursor_unsupported")

    def test_search_and_tree_remain_visible_and_report_omitted_material(self):
        from agent.evaluation.repository_context import repository_search, repository_tree, load_structure, research_tools
        from agent.workspace import workspace_root_scope
        with tempfile.TemporaryDirectory() as directory, workspace_root_scope(directory):
            for i in range(20):
                Path(directory, f"source{i:02}.py").write_bytes(b"needle = 1\n")
            result = repository_search.invoke({"directory": ".", "search_term": "needle"})
            self.assertTrue(result["ok"], result)
            self.assertEqual(len(result["results"]), 5)
            self.assertEqual(result["omitted_items"], 15)
            self.assertTrue(result["truncated"])
            self.assertIsNone(result["continuation"])
            self.assertLessEqual(len(result["content"].encode()), 2048)
            self.assertEqual(result["content_hash"], hashlib.sha256(result["content"].encode()).hexdigest())
            tree = repository_tree.invoke({})
            self.assertIn("source", tree["content"])
            self.assertTrue(tree["truncated"])
            self.assertIn("[UNTRUSTED EVIDENCE]", load_structure())
            self.assertEqual(len(research_tools()), 3)

    def test_raw_toolnode_reads_staged_working_copy(self):
        from langchain_core.messages import AIMessage
        from langgraph.graph import StateGraph, START, END
        from langgraph.prebuilt import ToolNode
        from agent.developer.state import SoftwareDeveloperState
        from agent.editing import WorkspaceEditor, EditProposal, EditOperation
        from agent.evaluation.repository_context import repository_raw_file
        from agent.workspace import workspace_root_scope
        with tempfile.TemporaryDirectory() as directory, workspace_root_scope(directory):
            Path(directory, "a.py").write_bytes(b"value=1\n")
            editor = WorkspaceEditor(directory)
            transaction = editor.begin("a.py").transaction
            staged = editor.stage(transaction, EditProposal(task_id="task.step", path="a.py", operation=EditOperation.EDIT,
                old_text="value=1", new_text="value=2\ndef staged(): pass", base_hash=transaction.base_hash))
            self.assertTrue(staged.ok)
            graph = StateGraph(SoftwareDeveloperState)
            graph.add_node("tools", ToolNode([repository_raw_file], messages_key="atomic_implementation_research"))
            graph.add_edge(START, "tools"); graph.add_edge("tools", END)
            state = graph.compile().invoke({"current_file_transaction": staged.transaction,
                "atomic_implementation_research": [AIMessage(content="", tool_calls=[{"name": "get_raw_file_content",
                    "args": {"file_path": "a.py", **args}, "id": key, "type": "tool_call"}
                    for key, args in (("read", {}), ("line", {"start_line": 2}), ("symbol", {"symbol_name": "staged"}))])]})
            results = {m.tool_call_id: json.loads(m.content) for m in state["atomic_implementation_research"][1:]}
            self.assertIn("value=2", results["read"]["content"])
            for key in ("read", "line", "symbol"):
                self.assertEqual(results[key]["view"], "working")
            for key in ("line", "symbol"):
                self.assertEqual(results[key]["content"], "def staged(): pass\n")
                self.assertEqual(results[key]["range"]["start_line"], 2)
            self.assertEqual(Path(directory, "a.py").read_bytes(), b"value=1\n")

    def test_projection_retains_task_and_complete_recent_pairs_without_state_mutation(self):
        from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
        from agent.evaluation.repository_context import project_research_context, ContextBudgetError
        task = HumanMessage(content="Original unhinted task")
        messages = [task]
        for i in range(8):
            messages.extend([AIMessage(content="", tool_calls=[{"name": "read", "args": {}, "id": str(i), "type": "tool_call"}]),
                             ToolMessage(content="evidence" * 30, tool_call_id=str(i))])
        original = [message.model_dump() for message in messages]
        projected = project_research_context(messages, max_bytes=1500, max_messages=8)
        self.assertIs(projected[0], task)
        self.assertIn("[CONTEXT OMITTED]", projected[1].content)
        self.assertEqual([message.model_dump() for message in messages], original)
        self.assertEqual((len(projected) - 2) % 2, 0)
        for index in range(2, len(projected), 2):
            self.assertIn("[UNTRUSTED TOOL CALL]", projected[index].content)
            self.assertIn("[UNTRUSTED EVIDENCE]", projected[index + 1].content)
        encoded = json.dumps([{"role": m.type, "content": m.content} for m in projected], ensure_ascii=False, separators=(",", ":")).encode()
        self.assertLessEqual(len(encoded), 1500)
        self.assertEqual(project_research_context([]), [])
        with self.assertRaises(ContextBudgetError): project_research_context([HumanMessage(content="x" * 100)], max_bytes=30)

    def test_developer_scratchpad_without_initial_task_does_not_split_first_pair(self):
        from langchain_core.messages import AIMessage, ToolMessage
        from agent.evaluation.repository_context import project_research_context
        messages = []
        for i in range(3):
            messages.extend([AIMessage(content="", tool_calls=[{"name": "read", "args": {}, "id": str(i), "type": "tool_call"}]),
                             ToolMessage(content="evidence", tool_call_id=str(i))])
        projected = project_research_context(messages, max_messages=3)
        self.assertEqual(len(projected), 3)
        self.assertIn("[CONTEXT OMITTED]", projected[0].content)
        self.assertIn("[UNTRUSTED TOOL CALL]", projected[1].content)
        self.assertIn("call_id: 2", projected[1].content)
        self.assertIn("[UNTRUSTED EVIDENCE]", projected[2].content)


if __name__ == "__main__": unittest.main()
