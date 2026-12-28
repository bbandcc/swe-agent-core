"""Conservative evidence projection on synthetic paired repository messages."""
import hashlib
import json
import unittest

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from agent.evaluation.repository_context import project_research_context


def read(key, content, start=0, path="src/a.py", version="v1", truncated=False):
    data = dict(path=path, ok=True, content=content, content_version=version, view="disk",
                content_hash=hashlib.sha256(content.encode()).hexdigest(), truncated=truncated,
                matched_symbol="solve", range=dict(start_byte=start, end_byte=start+len(content.encode()),
                                                    start_line=1, total_bytes=2048))
    return exchange(key, "get_raw_file_content", data, dict(file_path=path, start_byte=start))


def exchange(key, name, data, args):
    return [AIMessage("", tool_calls=[dict(id=key, name=name, args=args)],
                      additional_kwargs={"reasoning_content": "private-text"}),
            ToolMessage(json.dumps(data, ensure_ascii=False), tool_call_id=key, name=name)]


def project(messages, **kwargs):
    return project_research_context([HumanMessage("task"), *messages], thinking_mode="enabled",
                                    compact_evidence=True, **kwargs)


class EvidenceProjection(unittest.TestCase):
    def test_search_only_removes_identical_mirror(self):
        items = [dict(path="a.py", match_line=2, symbol="目标")]
        mirror = json.dumps(items, ensure_ascii=False, separators=(",", ":"))
        for text in (mirror, mirror+" extra"):
            payload = dict(ok=True, results=items, content=text, truncated=True, omitted_items=3, path=".")
            result = project(exchange("s", "search_keyword_in_directory", payload, {"directory": "."}))[1]
            data = json.loads(result.content.partition("\ncontent: ")[2])
            self.assertEqual(data["results"], items)
            self.assertEqual(data["omitted_items"], 3)
            self.assertEqual(data.get("content"), None if text == mirror else text)

    def test_overlap(self):
        shared = "定位" * 100
        messages = read("first", "早"+shared, truncated=True) + read("last", shared+"尾", 3)
        original = [m.model_dump() for m in messages]
        view = project(messages)
        self.assertEqual(len(view), 3)
        self.assertNotIn(shared, view[1].content)
        for key in ("早", "solve", "src/a.py", "start_line", "truncated", "true", "last", "first"):
            self.assertIn(key, view[1].content)
        self.assertIn(shared+"尾", view[2].content)
        self.assertNotIn("private-text", str(view))
        self.assertEqual(original, [m.model_dump() for m in messages])

    def test_repeat_and_latest_pair_survive_budget(self):
        content = "重复" * 160
        messages = read("a", content) + read("b", content)
        view = project(messages, max_bytes=2300)
        self.assertEqual(len(view), 3)
        self.assertIn("call_id: a", view[1].content)
        self.assertNotIn(content, view[1].content)
        self.assertIn(content, view[2].content)
        for item in view[1:]:
            self.assertIn("[UNTRUSTED EVIDENCE]", item.content)
        recent = project(messages, max_bytes=1800)
        self.assertIn("CONTEXT OMITTED", recent[1].content)
        self.assertIn("call_id: b", recent[-1].content)
        self.assertIn(content, recent[-1].content)
        size = json.dumps([dict(role=m.type, content=m.content) for m in recent],
                          ensure_ascii=False, separators=(",", ":"))
        self.assertLessEqual(len(size.encode()), 1800)

    def test_conflict_different_sources_and_missing_result(self):
        text = "match" * 100
        for other in (read("b", text, path="src/b.py"), read("b", text, version="v2"),
                      read("b", "other"*100), read("b", text, start=501)):
            view = project(read("a", text) + other)
            self.assertIn(text, view[1].content)
        missing = project(read("a", text)[:1] + read("b", text))
        self.assertIn("missing_tool_message", missing[1].content)
        self.assertIn(text, missing[2].content)
