"""Unhinted runtime seam acceptance; no real provider dispatch."""
from pathlib import Path
import json
import hashlib
import tempfile
import unittest

import httpx
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage


def invalid_thinking_history(body):
    if body.get("thinking", {}).get("type") != "enabled":
        return False
    return any(m["role"] == "tool" or (m["role"] == "assistant" and not m.get("reasoning_content"))
               for m in body["messages"])


class RepositoryRuntimeTests(unittest.TestCase):
    def test_two_round_compaction_retains_first_evidence(self):
        from tests.evaluation.test_r10_evidence import read

        shared = "a"*1850
        messages = [HumanMessage("find the fix " + "x"*3200),
                    *read("first", "first clue"+shared), *read("second", shared+"end clue", 10)]
        with tempfile.TemporaryDirectory() as directory:
            for compact in (False, True):
                runtime, sent, _ = self.sdk_runtime(directory, compact=compact)
                result = runtime.architect.conduct_research(dict(
                    implementation_research_scratchpad=messages, codebase_structure="repo"))
                self.assertIsNone(result.error_code, result)
                prompt = "".join(m["content"] or "" for m in sent[0]["messages"])
                self.assertEqual("CONTEXT OMITTED" in prompt, not compact)
                self.assertEqual("first clue" in prompt, compact)
                self.assertIn("end clue", prompt)
                if compact:
                    self.assertIn("duplicate_bytes", prompt)

    def test_exhausted_excerpt_budget_omits_even_one_character(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime, sent, _ = self.sdk_runtime(directory, reply="ok")
            feedback = dict(attempt=1, status="regression", baseline_results=[], post_results=[],
                            local_edit=dict(code="match_not_found", message="x"*690, excerpt="界"))
            result = runtime.developer.propose_existing_file_edit(dict(
                task="edit", file_path="a.py", research=[], file_content="x",
                additional_context="", verification_feedback=feedback))
            self.assertIsNone(result.error_code, result)
            prompt = "".join(m["content"] for m in sent[0]["messages"])
            raw = prompt.split("those fields.")[1].split("## Task")[0].strip()
            self.assertNotIn("excerpt", json.loads(raw)["local_edit"])
            self.assertLessEqual(len(json.dumps(raw, ensure_ascii=False).encode()), 1024)

    def test_repair_retains_local_excerpt_under_escaped_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime, sent, _ = self.sdk_runtime(directory, reply="ok")
            feedback = dict(attempt=1, status="regression", baseline_results=[],
                post_results=[dict(cases=[dict(case_id="test-private", status="fail")])],
                local_edit=dict(code="match_not_found", attempt=1, excerpt='anchor\n界"\\' * 300))
            result = runtime.developer.propose_existing_file_edit(dict(
                task="edit", file_path="a.py", research=[], file_content="x",
                additional_context="", verification_feedback=feedback))
            self.assertIsNone(result.error_code, result)
            prompt = "".join(m["content"] for m in sent[0]["messages"])
            raw = prompt.split("those fields.")[1].split("## Task")[0].strip()
            view = json.loads(raw)
            self.assertIn("anchor", view["local_edit"]["excerpt"])
            self.assertLessEqual(len(json.dumps(raw, ensure_ascii=False).encode()), 1024)
            self.assertEqual(view["case_ids"], ["anon0"])
            self.assertNotIn("test-private", raw)

    def test_developer_shrinks_tree_before_rejecting_large_request(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime, sent, _ = self.sdk_runtime(directory)
            values = dict(development_task="x" * 4900, file_content="f" * 2048,
                          target_file="a.py", codebase_structure="tree" * 500,
                          additional_context="", atomic_implementation_research=[])
            result = runtime.developer.research_atomic_task(values)
            self.assertIsNone(result.error_code, result)
            prompt = "".join(m["content"] for m in sent[0]["messages"])
            self.assertIn(values["development_task"], prompt)
            self.assertIn("[/TRUSTED REPOSITORY SCOPE]", prompt)
            self.assertIn("range=0:512", prompt)
            rejected = runtime.developer.research_atomic_task(dict(values, development_task="x"*9000))
            self.assertIn("COMBINED_INPUT_LIMIT", rejected.error)
            self.assertEqual(len(sent), 1)

    def test_research_prompt_only_shows_anonymous_repair_feedback(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime, sent, _ = self.sdk_runtime(directory)
            values = dict(development_task="fix", file_content="x", target_file="a.py",
                          additional_context="", codebase_structure="tree", atomic_implementation_research=[])
            call = runtime.developer.research_atomic_task
            self.assertIsNone(call(values).error_code)
            cases = [dict(case_id="test_observer::test_case[c0000]", status="fail"),
                     dict(case_id="private_case", status="fail")]
            values["verification_feedback"] = dict(attempt=1, status="regression", baseline_results=[],
                post_results=[dict(cases=cases, stdout="private_output", argv=["private_cmd"])])
            self.assertIsNone(call(values).error_code)
            plain, repair = ("".join(m["content"] for m in body["messages"]) for body in sent)
            self.assertNotIn("diagnostic_data_trust", plain)
            self.assertIn("c0000", repair)
            self.assertIn("anon0", repair)
            self.assertNotIn("private_", repair)
            self.assertIn("COMBINED_INPUT_LIMIT", call(dict(values, development_task="x"*8192)).error)

    def test_bounded_feedback(self):
        cases = [{"case_id": "界" * 4096, "status": "failed"}] + [
            {"case_id": f"c{i:04}", "status": "failed"} for i in range(1000)]
        feedback = dict(attempt=1, status="regression", baseline_results=[],
                        post_results=[dict(cases=cases, argv=["private"])])
        with tempfile.TemporaryDirectory() as directory:
            runtime, sent, _ = self.sdk_runtime(directory, reply="ok")
            values = dict(task="edit", file_path="a.py", research=[], file_content="x",
                          additional_context="", verification_feedback=feedback)
            call = runtime.developer.propose_existing_file_edit
            self.assertIsNone(call(values).error_code)
            prompt = "".join(m["content"] for m in sent[0]["messages"])
            raw = prompt.split("those fields.")[1].split("## Task")[0].strip()
            view = json.loads(raw)
            self.assertLessEqual(len(json.dumps(raw, ensure_ascii=False).encode()), 1024)
            self.assertTrue(view["truncated"])
            self.assertEqual(view["post"]["failed"], 1001)
            self.assertIn("c0000", raw)
            self.assertNotIn("private", raw)
            self.assertIn("COMBINED_INPUT_LIMIT", call(dict(values, task="x"*9000)).error)

    def test_native_feedback_sizes_and_changed_cases(self):
        def size(value):
            return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())

        for total, count in ((9627, 57), (15413, 100)):
            cases = [{"case_id": f"test_observer::test_case[c{i:04}]", "status": "pass"}
                     for i in range(count)]
            post = [*cases[:-1], dict(cases[-1], status="fail")]
            feedback = dict(attempt=1, status="regression", baseline_results=[dict(cases=cases)],
                            post_results=[dict(cases=post, stdout="")])
            feedback["post_results"][0]["stdout"] = "x" * (total - size(feedback))
            with tempfile.TemporaryDirectory() as directory:
                runtime, sent, _ = self.sdk_runtime(directory, reply="ok")
                result = runtime.developer.propose_existing_file_edit(dict(
                    task="edit", file_path="a.py", research=[], file_content="x",
                    additional_context="", verification_feedback=feedback))
                self.assertIsNone(result.error_code)
                prompt = "".join(m["content"] for m in sent[0]["messages"])
                raw = prompt.split("those fields.")[1].split("## Task")[0].strip()
                self.assertEqual(size(feedback), total)
                self.assertLessEqual(size(raw), 1024)
                self.assertLessEqual(12114 - 9627 + size(raw), 3511)
                view = json.loads(raw)
                self.assertEqual(view["case_ids"], [f"c{count-1:04}"])
                self.assertEqual(view["baseline"]["passed"], count)
                self.assertEqual(view["post"]["failed"], 1)

    def test_default_r8_config_preserves_c0_v7_digest(self):
        from agent.config import ModelSettings
        from agent.runtime import RunConfig, semantic_config_digest
        from agent.runtime.semantics import SEMANTIC_CONFIG_SCHEMA_VERSION
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory, "src")
            workspace.mkdir()
            model = ModelSettings("deepseek", "deepseek-v4-flash", "https://api.deepseek.com", None)
            config = RunConfig(workspace, Path(directory, "runtime"), model, 2048, (),
                               timeout_seconds=1100, max_steps=100)
            self.assertEqual(SEMANTIC_CONFIG_SCHEMA_VERSION, 7)
            self.assertEqual(semantic_config_digest(config),
                "948b5b801dfecc29209c2e2be63e833676dd701b2cf306f92f51e41548dcb4b5")

    def test_architect_prompts_require_evidence_and_concrete_edits(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime, sent, _ = self.sdk_runtime(directory, reply='{"tasks":[]}', json_plan=True)
            values = dict(implementation_research_scratchpad=[], codebase_structure="src")
            runtime.architect.plan_next_step(values)
            runtime.architect.conduct_research(values)
            runtime.architect.extract_implementation_plan(dict(
                research_findings=[], codebase_structure="src", output_format="schema"))
            self.assertEqual(len(sent), 3)
            for request in sent:
                prompt = "\n".join(m["content"] for m in request["messages"])
                self.assertIn("workspace-relative", prompt)
                self.assertNotIn("start with: ./workspace_repo/", prompt)
            self.assertNotIn("./workspace_repo/src/main.py", prompt)
            for phrase in ("repository tool evidence", "locate, inspect, check, or read",
                           "additional_context", "line number or byte offset"):
                self.assertIn(phrase, prompt)

    def test_structured_prompts_and_compact_plan_contracts_have_no_contradictions(self):
        from helpers.prompts import markdown_to_prompt_template

        plan_next = markdown_to_prompt_template("agent/architect/prompts/plan_next_step_prompt.md")
        plan_next_text = "\n".join(
            m.content for m in plan_next.format_messages(
                implementation_research_scratchpad=[], codebase_structure="src/a.py"
            )
        )
        for forbidden in ("## Analysis", "## Reasoning", "## Verdict", "Hypothesis:",
                          "Your output should follow this structure"):
            self.assertNotIn(forbidden, plan_next_text)
        self.assertIn("ResearchStep", plan_next_text)
        self.assertIn("workspace-relative", plan_next_text)

        for path in ("agent/architect/prompts/check_research_already_explored.md",
                     "agent/architect/prompts/compact_check.md"):
            template = markdown_to_prompt_template(path)
            rendered = "\n".join(m.content for m in template.format_messages(implementation_research_scratchpad=[]))
            for forbidden in ("## Analysis", "## Reasoning", "## Verdict", "Hypothesis:"):
                self.assertNotIn(forbidden, rendered)
            self.assertIn("ResearchEvaluation", rendered)

        compact_plan = markdown_to_prompt_template("agent/architect/prompts/compact_plan.md")
        compact_plan_text = "\n".join(
            m.content for m in compact_plan.format_messages(
                research_findings=[], codebase_structure="src/a.py", output_format="{}"
            )
        )
        self.assertNotIn("If evidence is insufficient", compact_plan_text)
        self.assertIn("already fully implemented", compact_plan_text)
        self.assertIn("Never use `no_changes` to report research gaps", compact_plan_text)
        self.assertIn("ready", compact_plan_text)

    def test_no_changes_plan_is_non_retryable_plan_status_rejection(self):
        from agent.architect.runtime import InvalidPlanFormat
        from agent.common.entities import ImplementationPlan
        from langchain_core.output_parsers import JsonOutputParser

        reply = json.dumps({"status": "no_changes", "no_change_reason": "insufficient evidence", "tasks": []})
        with tempfile.TemporaryDirectory() as directory:
            runtime, sent, _ = self.sdk_runtime(directory, reply=reply, json_plan=True)
            result = runtime.architect.extract_implementation_plan({
                "research_findings": [HumanMessage(content="Findings")],
                "codebase_structure": "repository",
                "output_format": JsonOutputParser(pydantic_object=ImplementationPlan).get_format_instructions(),
            })
            self.assertEqual(len(sent), 1)
            self.assertIsNone(result.value)
            self.assertNotIsInstance(result, InvalidPlanFormat)
            self.assertEqual(result.error_code.value, "model_output_invalid")
            self.assertEqual(result.error, "Repository plan rejected: reason=plan_status; task_index=none.")
            self.assertEqual(result.usage.input_tokens, 10)

    def assert_file_view(self, source, start, research, *, task="Update code", context="", study=False, whole_lines=False):
        with tempfile.TemporaryDirectory() as directory:
            runtime, sent, _ = self.sdk_runtime(directory,
                reply="<<<<<<< SEARCH\nvalue=1\n=======\nvalue=2\n>>>>>>> REPLACE")
            values = dict(file_content=source, additional_context=context)
            if study:
                result = runtime.developer.research_atomic_task(dict(values, development_task=task,
                    target_file="a.py", atomic_implementation_research=research, codebase_structure="tree"))
            else:
                result = runtime.developer.propose_existing_file_edit(dict(values, task=task,
                    file_path="a.py", research=research, verification_feedback={}))
            self.assertIsNone(result.error_code, result)
            prompt = "\n".join(m["content"] for m in sent[0]["messages"])
            raw = source.encode()
            if len(raw) <= 2048:
                self.assertIn(source, prompt)
                self.assertNotIn("FILE EXCERPT", prompt)
                return
            excerpt = raw[start:start + 2048].decode(errors="ignore")
            if whole_lines:
                excerpt = excerpt[:excerpt.rindex("\n")+1]
                self.assertIn("return body_end", excerpt)
            header = (f"[UNTRUSTED FILE EXCERPT; INCOMPLETE] total_utf8_bytes={len(raw)} "
                      f"sha256={hashlib.sha256(raw).hexdigest()} range={start}:{start + len(excerpt.encode())}")
            self.assertIn(header + "\n" + excerpt + "\n[INCOMPLETE VIEW:", prompt)

    @staticmethod
    def exchange(name, payload, key="call"):
        return [AIMessage(content="", tool_calls=[dict(name=name, args={}, id=key)]),
                ToolMessage(content=json.dumps(payload), name=name, tool_call_id=key)]

    def test_located_views_favor_body_success_even_after_ambiguous_lookup(self):
        from agent.evaluation.repository_context import file_window_start, repository_raw_file
        from agent.workspace import workspace_root_scope
        prefix = "# 界\n" * 522
        source = (prefix + "def mask():\n" + "    # body\n"*125 + "    return body_end\n" + "# filler\n"*300
                  + "class A:\n    def header(self): pass\nclass B:\n    def header(self): pass\n")
        with tempfile.TemporaryDirectory() as directory, workspace_root_scope(directory):
            Path(directory, "a.py").write_bytes(source.encode())
            ambiguous = repository_raw_file.invoke({"file_path": "a.py", "symbol_name": "header"})
            self.assertEqual(ambiguous["error_code"], "ambiguous_symbol")
            for args in ({"start_line": 523}, {"symbol_name": "mask"}):
                page = repository_raw_file.invoke({"file_path": "a.py", **args})
                self.assertTrue(page["ok"], page)
                messages = self.exchange(repository_raw_file.name, page, "target")
                messages += self.exchange(repository_raw_file.name, ambiguous, "later")
                start = len(prefix.encode()) - 510  # 85 complete UTF-8 lines
                values = dict(file_path="a.py", research=messages)
                self.assertEqual(file_window_start(values, source.encode(), 2048), start)
                self.assert_file_view(source, start, messages, context="line 1",
                                      study="start_line" in args, whole_lines=True)

        # A single oversized target line cannot fit whole. Keep the anchor and valid UTF-8.
        prefix = "x"*3000 + "\r\n"
        long_line = prefix + "界"*1000
        messages = self.exchange("get_raw_file_content", dict(
            ok=True, path="a.py", range=dict(start_byte=len(prefix), start_line=2)))
        self.assert_file_view(long_line, len(prefix), messages)

    def test_direct_edit_folds_tool_calls_and_keeps_page_after_graph_folding(self):
        from agent.common.tool_message_renderer import render_tool_messages
        from agent.developer.workflow_support import strip_ai_tool_call_metadata

        history = self.exchange("get_raw_file_content",
            dict(ok=True, path="a.py", range=dict(start_byte=4096)))
        folded = strip_ai_tool_call_metadata(render_tool_messages(history))
        for messages in (history, folded):
            with tempfile.TemporaryDirectory() as directory:
                runtime, sent, _ = self.sdk_runtime(directory, reply="ok")
                result = runtime.developer.propose_existing_file_edit(dict(
                    task="edit", file_path="a.py", research=messages, file_content="x"*8192,
                    additional_context="", verification_feedback={}))
                self.assertIsNone(result.error_code, result)
                turns = sent[0]["messages"]
                self.assertTrue(any("range=4096:6144" in m["content"] for m in turns))
                self.assertFalse(any(m["role"] == "assistant" and "[UNTRUSTED TOOL CALL]" in m["content"]
                                     for m in turns))
                self.assertTrue(any(m["role"] == "user" and "[UNTRUSTED EVIDENCE]" in m["content"]
                                    and "[UNTRUSTED TOOL CALL]" in m["content"] for m in turns))

    def test_edit_view_uses_latest_successful_target_page_before_history_clipping(self):
        from agent.common.tool_message_renderer import render_tool_messages
        from agent.evaluation.repository_context import repository_raw_file
        from agent.workspace import workspace_root_scope

        source = "x" * 8048 + "value=1\n" + "界" * 1000
        with tempfile.TemporaryDirectory() as directory, workspace_root_scope(directory):
            Path(directory, "a.py").write_bytes(source.encode())
            page = repository_raw_file.invoke({"file_path": "a.py", "start_byte": 8048})
            self.assertTrue(page["ok"], page)
        read = "get_raw_file_content"
        messages = self.exchange(read, dict(ok=True, path="a.py", range=dict(start_byte=0)), "first")
        messages += self.exchange(read, page, "latest")
        messages += self.exchange(read, dict(ok=False, path="a.py", range=dict(start_byte=1)), "failed")
        messages += self.exchange(read, dict(ok=True, path="b.py", range=dict(start_byte=2)), "other")
        messages += self.exchange("search_keyword_in_directory",
            dict(ok=True, results=[dict(path="a.py", match_line=1)]), "search")
        self.assert_file_view(source, 8048, render_tool_messages(messages), context="line 1")

    def test_search_view_centers_same_file_line_or_byte_on_utf8_boundaries(self):
        from agent.evaluation.repository_context import repository_search
        from agent.workspace import workspace_root_scope
        source = "界" * 2000 + "\r\nvalue=1\n" + "界" * 1000
        with tempfile.TemporaryDirectory() as directory, workspace_root_scope(directory):
            Path(directory, "a.py").write_bytes(source.encode())
            search = repository_search.invoke({"directory": ".", "search_term": "value"})
            self.assertTrue(search["ok"], search)
        search["results"].insert(0, dict(path="b.py", match_line=1))
        for hit in (search, dict(ok=True, results=[dict(path="./a.py", range=dict(start_byte=6002))])):
            messages = self.exchange("search_keyword_in_directory", hit)
            # 6002 - 1024 lands inside 界. Both edges must snap to character boundaries.
            self.assert_file_view(source, 4977, messages, context="line 1", study=True)

    def test_edit_view_uses_explicit_line_or_exact_symbol_then_falls_back(self):
        source = "def parse_more(): pass\n" + "# filler\n" * 500
        offset = len(source.encode())
        source += "def parse(): return 1\n" + "# end\n" * 500
        for task, context in (("Change behavior", "a.py line 502"),
                              ("Change behavior", f"a.py byte offset {offset}"),
                              ("Change `parse`", ""), ("Update parse()", "")):
            self.assert_file_view(source, offset - 1024, [], task=task, context=context)
        invalid = self.exchange("get_raw_file_content",
            dict(ok=True, path="a.py", range=dict(start_byte=999999)))
        self.assert_file_view(source, 0, invalid, task="Change `pars`", context="line 999999")
        self.assert_file_view("def parse(): return 1\n", 0, [], context="line 1")

    def test_json_plan_keeps_pylint_size_task_scope_and_evidence(self):
        from agent.common.entities import ImplementationPlan
        from agent.evaluation.repository_candidate import CandidatePolicy
        from agent.evaluation.repository_plan import validate_repository_plan
        from langchain_core.output_parsers import JsonOutputParser

        policy = CandidatePolicy(editable_prefixes=("src",))
        reply = json.dumps({"status": "ready", "no_change_reason": "", "tasks": [{
            "file_path": "src/main.py", "logical_task": "Handle empty values",
            "atomic_tasks": [{"atomic_task": "Return zero in parse for empty input",
                              "additional_context": "src/main.py parse line 73"}]}]})
        schema = JsonOutputParser(pydantic_object=ImplementationPlan).get_format_instructions()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "src").mkdir()
            (root / "src/main.py").write_bytes(b"def parse(): pass\n")
            runtime, sent, _ = self.sdk_runtime(root, reply=reply, policy=policy, json_plan=True)
            for size in (4341, 4500):
                task = "\n" * 230 + "x" * (size - 462)
                self.assertEqual(len(json.dumps(task).encode()), size)
                evidence = "src/main.py parse line 73 " + "x" * 1050
                result = runtime.architect.extract_implementation_plan({
                    "research_findings": [HumanMessage(content=task),
                        AIMessage(content="", tool_calls=[dict(name="get_raw_file_content",
                            args={"file_path": "src/main.py"}, id="read")]),
                        ToolMessage(content=evidence, tool_call_id="read")],
                    "codebase_structure": "src/main.py\n" * 200, "output_format": schema})
                self.assertIsNone(result.error_code, result)
                self.assertEqual(result.value, ImplementationPlan.model_validate_json(reply))
                self.assertTrue(validate_repository_plan(result.value, root, policy).allowed)
                prompt = "\n".join(m["content"] for m in sent[-1]["messages"])
                for item in (task, evidence, "[TRUSTED REPOSITORY SCOPE]", "TREE EXCERPT",
                             '"no_change_reason"', '"additional_context"', "1-32"):
                    self.assertIn(item, prompt)
                self.assertNotIn(schema, prompt)
                contract = sent[-1]["messages"][-1]["content"].split("following format:")[-1].strip()
                self.assertLessEqual(len(contract.encode()), 450)
                for key in ("status", "file_path", "logical_task", "atomic_tasks", "atomic_task"):
                    self.assertIn(f'"{key}"', contract)
                self.assertLessEqual(len(json.dumps(sent[-1], separators=(",", ":")).encode()), 16384)

    def test_plan_extraction_keeps_the_same_long_original_task(self):
        from agent.common.entities import ImplementationPlan
        from langchain_core.output_parsers import JsonOutputParser
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / 'a.py').write_text('value = 1\n', encoding='utf-8')
            reply = json.dumps({'tasks': [{'file_path': 'a.py', 'logical_task': 'Fix value',
                'atomic_tasks': [{'atomic_task': 'Update value'}]}]})
            runtime, sent, cap = self.sdk_runtime(directory, reply=reply)
            task = 'line\n' * 700 + 'END-OF-ORIGINAL-TASK'
            result = runtime.architect.extract_implementation_plan({
                'research_findings': [HumanMessage(content=task)],
                'codebase_structure': 'source/module.py\n' * 50,
                'output_format': JsonOutputParser(pydantic_object=ImplementationPlan).get_format_instructions()})
            self.assertIsNone(result.error_code, result)
            self.assertIsNotNone(result.value)
            self.assertIn(task, '\n'.join(m['content'] or '' for m in sent[0]['messages']))
            self.assertLessEqual(len(json.dumps(sent[0], ensure_ascii=False,
                separators=(',', ':')).encode()), 16384)
            self.assertEqual(cap.summary()['requests'], 1)

    def test_initial_task_uses_remaining_combined_budget_without_truncation(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime, sent, cap = self.sdk_runtime(directory,
                reply={'reasoning': 'Inspect repository', 'hypothesis': 'Check the failing behavior'})
            task = 'line\n' * 780 + 'END-OF-ORIGINAL-TASK'
            result = runtime.architect.plan_next_step({
                'implementation_research_scratchpad': [HumanMessage(content=task)],
                'codebase_structure': 'repository'})
            self.assertIsNone(result.error_code, result)
            self.assertIn(task, '\n'.join(m['content'] or '' for m in sent[0]['messages']))
            self.assertLessEqual(len(json.dumps(sent[0], ensure_ascii=False,
                separators=(',', ':')).encode()), 16384)
            self.assertEqual(cap.summary()['requests'], 1)

    def test_input_refusal_keeps_safe_reason_and_never_calls_provider(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime, sent, cap = self.sdk_runtime(directory)
            secret = 'private-original-task-' * 2000
            result = runtime.architect.plan_next_step({
                'implementation_research_scratchpad':[HumanMessage(content=secret)],
                'codebase_structure':'repository'})
            self.assertEqual(result.error_code.value, 'model_request_rejected')
            self.assertEqual(result.error, 'Repository model input rejected: reason=ORIGINAL_TASK_LIMIT.')
            self.assertEqual(result.usage.cost_source, 'not_dispatched')
            self.assertEqual(sent, []);self.assertEqual(cap.summary()['requests'],0)
            self.assertNotIn('private-original-task-',repr(result))

    def test_developer_shares_combined_budget_without_losing_task_or_mutating_history(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime, sent, cap = self.sdk_runtime(directory)
            task = '保留原始任务' * 100
            messages = []
            for i in range(10):
                content = 'LATEST-CONFIRMED-FILE ' * 15 if i == 9 else 'older evidence ' * 50
                messages.extend([AIMessage(content='', tool_calls=[{'name':'get_raw_file_content',
                    'args':{'file_path':'a.py'},'id':str(i),'type':'tool_call'}]),
                    ToolMessage(content=content, tool_call_id=str(i))])
            original = [m.model_dump() for m in messages]
            values = {'development_task':task, 'file_content':'# source\n' * 700,
                'target_file':'a.py', 'codebase_structure':'tree\n' * 300,
                'additional_context':'preserved constraint ' * 65,
                'atomic_implementation_research':messages}
            result = runtime.developer.research_atomic_task(values)
            self.assertIsNone(result.error_code, result)
            self.assertEqual(len(sent), 1)
            body = sent[0]
            self.assertLessEqual(len(json.dumps(body,ensure_ascii=False,separators=(',',':')).encode()),16384)
            content = '\n'.join(m['content'] for m in body['messages'])
            self.assertIn(task, content)
            self.assertIn(values['additional_context'], content)
            self.assertIn('LATEST-CONFIRMED-FILE', content)
            self.assertIn('[CONTEXT OMITTED]', content)
            # The prompt may quote marker names. Only rendered message pairs are evidence.
            pairs = [m['content'].splitlines()[0] for m in body['messages']
                     if m['content'].startswith(('[UNTRUSTED TOOL CALL]\n', '[UNTRUSTED EVIDENCE]\n'))]
            self.assertTrue(pairs)
            self.assertEqual(pairs, ['[UNTRUSTED TOOL CALL]', '[UNTRUSTED EVIDENCE]'] * (len(pairs) // 2))
            self.assertEqual([m.model_dump() for m in messages], original)
            self.assertEqual(cap.summary()['requests'],1)

    def test_thinking_research_preserves_paired_evidence_within_budget(self):
        from agent.evaluation.repository_context import project_research_context
        history = [HumanMessage(content="inspect"), AIMessage(content="hypothesis")]
        with tempfile.TemporaryDirectory() as directory:
            runtime, sent, _ = self.sdk_runtime(directory, thinking="enabled")
            for i in range(2):
                history += self.exchange("get_raw_file_content", {"content": f"proof-{i}"}, str(i))
                result = runtime.architect.conduct_research(dict(
                    implementation_research_scratchpad=history, codebase_structure="src"))
                self.assertIsNone(result.error_code)
                self.assertTrue(sent[-1]["tools"])
                self.assertLessEqual(len(json.dumps(sent[-1]).encode()), 16384)
                evidence = [m["content"] for m in sent[-1]["messages"] if m["role"] == "user"
                            and "[UNTRUSTED PRIOR TOOL OBSERVATIONS]" in m["content"]]
                self.assertEqual(len(evidence), i + 1)
                for j, block in enumerate(evidence):
                    self.assertIn(f"proof-{j}", block)
            repair = runtime.developer.propose_existing_file_edit(dict(
                task="edit", file_path="a.py", file_content="x", additional_context="", research=history,
                verification_feedback=dict(attempt=1, status="regression", baseline_results=[], post_results=[])))
            self.assertIsNone(repair.error_code)
            prompt = "\n".join(m["content"] for m in sent[-1]["messages"])
            for token in ("regression", "proof-0", "proof-1"):
                self.assertIn(token, prompt)
            self.assertTrue(any(m.type == "ai" for m in project_research_context(history)))
            for i in range(2, 12):
                history += self.exchange("get_raw_file_content", {"content": "x" * 1800}, str(i))
            view = project_research_context(history, thinking_mode="enabled")
            raw = json.dumps([dict(role=m.type, content=m.content) for m in view], separators=(",", ":"))
            self.assertLessEqual(len(raw.encode()), 8192)
            self.assertIn("[CONTEXT OMITTED]", raw)
            self.assertIn("call_id: 11", raw)
            self.assertEqual(raw.count("[UNTRUSTED TOOL CALL]"), raw.count("[UNTRUSTED EVIDENCE]"))

    def sdk_runtime(self, root, reply="local research", usage=None, policy=None, *, json_plan=False,
                    thinking="disabled", compact=False):
        from langchain_deepseek import ChatDeepSeek
        from pydantic import SecretStr
        from agent.config import ModelSettings
        from agent.evaluation.pilot_spend import CappedDeepSeekTransport
        from agent.evaluation.repository_candidate import CandidatePolicy
        from agent.evaluation.repository_runtime import build_repository_runtimes
        sent = []
        def handler(request):
            sent.append(json.loads(request.content))
            if invalid_thinking_history(sent[-1]):
                return httpx.Response(400, json={"error": {"message": "invalid thinking history"}})
            message = {"role": "assistant", "content": reply}
            if isinstance(reply, dict):
                message = {"role": "assistant", "content": None, "tool_calls": [{
                    "id": "local-research", "type": "function", "function": {
                        "name": "ResearchStep", "arguments": json.dumps(reply)}}]}
            return httpx.Response(200, json={"id": "local", "object": "chat.completion", "created": 1,
                "model": "deepseek-flash", "choices": [{"index": 0, "message": message,
                "finish_reason": "stop"}], "usage": usage or {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}})
        ledger_directory = tempfile.TemporaryDirectory()
        self.addCleanup(ledger_directory.cleanup)
        tokens = 4096 if thinking == "enabled" else 2048
        cap = CappedDeepSeekTransport(httpx.MockTransport(handler), Path(ledger_directory.name) / "ledger",
                                      output_bound=tokens)
        client = httpx.Client(transport=cap, trust_env=False)
        self.addCleanup(client.close)
        settings = ModelSettings("deepseek", "deepseek-flash", "https://api.deepseek.com", SecretStr("local-runtime-dummy"))
        def factory(settings, *, max_output_tokens, request_timeout_seconds, max_retries):
            self.assertEqual(max_retries, 0)
            return ChatDeepSeek(model=settings.model, api_key=settings.api_key, base_url=settings.base_url,
                max_tokens=max_output_tokens, timeout=request_timeout_seconds, max_retries=0,
                extra_body={"thinking": {"type": thinking}}, http_client=client)
        runtime = build_repository_runtimes(settings, Path(root), model_factory=factory, compact_exchanges=compact,
            policy=policy or CandidatePolicy(), json_plan=json_plan, thinking_mode=thinking, max_output_tokens=tokens)
        return runtime, sent, cap

    def test_typed_multifile_multistep_plan_uses_independent_workspace_scope(self):
        from agent.common.entities import AtomicTask, ImplementationPlan, ImplementationTask
        from agent.evaluation.repository_candidate import CandidatePolicy
        from agent.evaluation.repository_runtime import repository_plan_allowed
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "src").mkdir()
            Path(directory, "src/a.py").write_bytes(b"a=1\n")
            plan = ImplementationPlan(tasks=[ImplementationTask(file_path=path, logical_task="fix", atomic_tasks=[
                AtomicTask(atomic_task="first"), AtomicTask(atomic_task="second")]) for path in ("src/a.py", "src/new.py")])
            self.assertTrue(repository_plan_allowed(plan, Path(directory), CandidatePolicy(editable_prefixes=("src",))))

    def test_plan_refuses_protected_absolute_escape_binary_and_duplicate_aliases(self):
        from agent.common.entities import AtomicTask, ImplementationPlan, ImplementationTask
        from agent.evaluation.repository_candidate import CandidatePolicy
        from agent.evaluation.repository_runtime import repository_plan_allowed
        def plan(*paths):
            return ImplementationPlan(tasks=[ImplementationTask(file_path=p, logical_task="fix",
                atomic_tasks=[AtomicTask(atomic_task="edit")]) for p in paths])
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "binary.py").write_bytes(b"\xff\x00")
            policy = CandidatePolicy(protected_paths=("oracle",))
            for path in ("../a.py", "/a.py", "C:/a.py", "oracle/test.py", ".git/config", ".env.local", "binary.py"):
                self.assertFalse(repository_plan_allowed(plan(path), Path(directory), policy), path)
            self.assertFalse(repository_plan_allowed(plan("a.py", "./a.py"), Path(directory), policy))

    def test_real_sdk_guarded_body_has_bounded_paired_context_and_original_state(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime, sent, cap = self.sdk_runtime(directory)
            messages = [HumanMessage(content="Unhinted issue")]
            for i in range(12):
                messages.extend([AIMessage(content="", tool_calls=[{"name": "get_raw_file_content", "args": {"file_path": "a.py"},
                    "id": str(i), "type": "tool_call"}]), ToolMessage(content="evidence" * 100, tool_call_id=str(i))])
            before = [m.model_dump() for m in messages]
            result = runtime.architect.conduct_research({"implementation_research_scratchpad": messages, "codebase_structure": "repository"})
            self.assertIsNone(result.error_code, result)
            self.assertEqual(len(sent), 1)
            body = sent[0]
            self.assertLessEqual(len(json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()), 16384)
            content = "\n".join(m["content"] for m in body["messages"])
            self.assertIn("Unhinted issue", content)
            self.assertIn("[CONTEXT OMITTED]", content)
            self.assertEqual(content.count("[UNTRUSTED TOOL CALL]"), content.count("[UNTRUSTED EVIDENCE]"))
            self.assertEqual(before, [m.model_dump() for m in messages])
            self.assertEqual(cap.summary()["requests"], 1)

    def test_oversized_original_task_is_rejected_before_model_dispatch_with_known_zero(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime, sent, cap = self.sdk_runtime(directory)
            result = runtime.architect.plan_next_step({"implementation_research_scratchpad": [HumanMessage(content="x" * 20000)],
                "codebase_structure": "repository"})
            self.assertEqual(result.error_code.value, "model_request_rejected")
            self.assertEqual(result.usage.cost_source, "not_dispatched")
            self.assertEqual(result.usage.cost_microusd, 0)
            self.assertEqual(sent, [])
            self.assertEqual(cap.summary()["requests"], 0)
            for timeout in (float("inf"), float("nan"), 0, -1, True):
                rejected = runtime.architect.conduct_research({"implementation_research_scratchpad": [],
                    "codebase_structure": "repository", "_model_request_timeout_seconds": timeout})
                self.assertEqual(rejected.error_code.value, "model_request_rejected")
                self.assertEqual(rejected.usage.cost_source, "not_dispatched")
            self.assertEqual(sent, [])

    def test_developer_sees_explicit_excerpt_but_editor_transaction_retains_full_source(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime, sent, _ = self.sdk_runtime(directory)
            source = "# source\n" * 700
            target = Path(directory, "a.py"); target.write_bytes(source.encode())
            # The same public S1 seam used by the graph retains all file bytes.
            from agent.editing import WorkspaceEditor
            transaction = WorkspaceEditor(directory).begin("a.py").transaction
            result = runtime.developer.research_atomic_task({"development_task": "inspect", "target_file": "a.py",
                "file_content": transaction.working_content, "additional_context": "", "codebase_structure": "repository",
                "atomic_implementation_research": []})
            self.assertIsNone(result.error_code, result)
            content = "\n".join(m["content"] for m in sent[0]["messages"])
            self.assertIn("[UNTRUSTED FILE EXCERPT; INCOMPLETE]", content)
            self.assertIn(hashlib.sha256(source.encode()).hexdigest(), content)
            self.assertEqual(transaction.working_content, source)
            self.assertEqual(target.read_bytes(), source.encode())

    def test_actual_extract_rejects_typed_out_of_scope_plan_after_retaining_real_usage(self):
        reply = json.dumps({"tasks": [{"file_path": "oracle/test.py", "logical_task": "bad", "atomic_tasks": [{"atomic_task": "edit"}]}]})
        from agent.common.entities import ImplementationPlan
        from langchain_core.output_parsers import JsonOutputParser
        from agent.evaluation.repository_candidate import CandidatePolicy
        with tempfile.TemporaryDirectory() as directory:
            runtime, sent, _ = self.sdk_runtime(directory, reply=reply, policy=CandidatePolicy(protected_paths=("oracle",)))
            result = runtime.architect.extract_implementation_plan({"research_findings": [HumanMessage(content="Findings")],
                "codebase_structure": "repository", "output_format": JsonOutputParser(pydantic_object=ImplementationPlan).get_format_instructions()})
            self.assertEqual(len(sent), 1)
            self.assertEqual(result.error_code.value, "model_output_invalid")
            self.assertIsNone(result.value)
            self.assertEqual(result.usage.input_tokens, 10)

    def test_actual_sdk_extract_accepts_two_files_with_multiple_atomic_steps(self):
        from agent.common.entities import ImplementationPlan
        from langchain_core.output_parsers import JsonOutputParser
        reply = json.dumps({"tasks": [{"file_path": path, "logical_task": "fix", "atomic_tasks": [
            {"atomic_task": "first"}, {"atomic_task": "second"}]} for path in ("a.py", "new/b.py")]})
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "a.py").write_bytes(b"a=1\n")
            runtime, sent, _ = self.sdk_runtime(directory, reply=reply)
            result = runtime.architect.extract_implementation_plan({"research_findings": [HumanMessage(content="Findings")],
                "codebase_structure": "repository", "output_format": JsonOutputParser(pydantic_object=ImplementationPlan).get_format_instructions()})
            self.assertIsNone(result.error_code, result)
            self.assertEqual(len(sent), 1)
            self.assertEqual(len(result.value.tasks), 2)
            self.assertEqual([len(t.atomic_tasks) for t in result.value.tasks], [2, 2])

    def test_edit_proposal_projects_research_and_s1_stages_against_complete_original(self):
        from agent.editing import WorkspaceEditor
        reply = "<<<<<<< SEARCH\nvalue=1\n=======\nvalue=2\n>>>>>>> REPLACE"
        with tempfile.TemporaryDirectory() as directory:
            source = "value=1\n" + "# tail\n" * 1000
            Path(directory, "a.py").write_bytes(source.encode())
            runtime, sent, _ = self.sdk_runtime(directory, reply=reply)
            research = []
            for i in range(15):
                research.extend([AIMessage(content="", tool_calls=[{"name": "get_raw_file_content", "args": {"file_path": "a.py"},
                    "id": str(i), "type": "tool_call"}]), ToolMessage(content="research" * 60, tool_call_id=str(i))])
            editor = WorkspaceEditor(directory)
            transaction = editor.begin("a.py").transaction
            response = runtime.developer.propose_existing_file_edit({"task": "Change value", "additional_context": "",
                "research": research, "file_path": "a.py", "file_content": transaction.working_content, "verification_feedback": {}})
            self.assertIsNone(response.error_code, response)
            content = "\n".join(m["content"] for m in sent[0]["messages"])
            self.assertIn("[CONTEXT OMITTED]", content)
            staged = runtime.developer.edit_executor().stage(transaction, response.value, task_id="step-1")
            self.assertTrue(staged.ok, staged)
            self.assertEqual(staged.transaction.working_content, source.replace("value=1", "value=2"))
            self.assertEqual(transaction.working_content, source)
            self.assertEqual(Path(directory, "a.py").read_bytes(), source.encode())


    def test_immutable_source_is_visible_but_existing_and_new_plan_targets_are_refused(self):
        from agent.common.entities import AtomicTask,ImplementationPlan,ImplementationTask
        from agent.evaluation.repository_candidate import CandidatePolicy
        from agent.evaluation.repository_runtime import repository_plan_allowed
        def plan(path):
            return ImplementationPlan(tasks=[ImplementationTask(file_path=path,logical_task='edit',
                atomic_tasks=[AtomicTask(atomic_task='change')])])
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/'astropy_helpers').mkdir()
            (root/'astropy_helpers/helper.py').write_bytes(b'fixed helper\n')
            (root/'.gitmodules').write_bytes(b'fixed config\n')
            policy=CandidatePolicy(immutable_paths=('astropy_helpers','.gitmodules'))
            runtime,_,_=self.sdk_runtime(directory,policy=policy)
            self.assertTrue(runtime.access_policy.check_read('astropy_helpers/helper.py').allowed)
            self.assertIn('astropy_helpers',runtime.load_structure())
            for path in ('astropy_helpers/helper.py','astropy_helpers/new.py','.gitmodules'):
                self.assertFalse(repository_plan_allowed(plan(path),root,policy,runtime.access_policy),path)
            self.assertTrue(repository_plan_allowed(plan('new_parent.py'),root,policy,runtime.access_policy))

    def test_actual_extract_rejects_immutable_target_before_s1_and_retains_usage(self):
        from agent.common.entities import ImplementationPlan
        from agent.evaluation.repository_candidate import CandidatePolicy
        from langchain_core.output_parsers import JsonOutputParser
        reply=json.dumps({'tasks':[{'file_path':'helpers/helper.py','logical_task':'edit',
            'atomic_tasks':[{'atomic_task':'change'}]}]})
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'helpers/helper.py';path.parent.mkdir();path.write_bytes(b'fixed\n')
            runtime,_,_=self.sdk_runtime(directory,reply=reply,policy=CandidatePolicy(immutable_paths=('helpers',)))
            result=runtime.architect.extract_implementation_plan({'research_findings':[HumanMessage(content='Findings')],
                'codebase_structure':'repository','output_format':JsonOutputParser(pydantic_object=ImplementationPlan).get_format_instructions()})
            self.assertEqual(result.error_code.value,'model_output_invalid')
            self.assertIsNone(result.value);self.assertEqual(result.usage.input_tokens,10)
            self.assertEqual(path.read_bytes(),b'fixed\n')

if __name__ == "__main__": unittest.main()
