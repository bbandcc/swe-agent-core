import tempfile
import unittest
from pathlib import Path

from agent.developer.editing import (
    DeveloperEditExecutor,
    SearchReplaceParseErrorCode,
    classify_search_replace_failure,
    extract_search_replace_old_text,
)
from agent.editing import EditErrorCode, EditStatus, WorkspaceEditor


def search_replace_block(old_text: str, new_text: str) -> str:
    return (
        f"<<<<<<< SEARCH\n{old_text}\n=======\n"
        f"{new_text}\n>>>>>>> REPLACE"
    )


class DeveloperEditExecutorTests(unittest.TestCase):
    def test_marker_padding_and_paired_rst_underlines_preserve_body(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory, "app.py")
            executor = DeveloperEditExecutor(WorkspaceEditor(directory))
            for indent in ("", "    "):
                title = indent + "Heading\n" + indent + "=======\n"
                old = title + "    before  "
                new = title + "\tafter  "
                target.write_bytes(old.encode())
                proposal = f"\t<<<<<<< SEARCH \n{old}\n  ======= \t\n{new}\n >>>>>>> REPLACE\t"
                self.assertEqual(extract_search_replace_old_text(proposal), old)
                result = executor.apply(executor.prepare("app.py"), proposal, task_id="edit")
                self.assertEqual(result.status, EditStatus.APPLIED)
                self.assertEqual(target.read_bytes(), new.encode())
            ambiguous = search_replace_block("one", "two\n  =======\t\nthree")
            self.assertEqual(classify_search_replace_failure(ambiguous),
                             SearchReplaceParseErrorCode.MULTIPLE_SEPARATORS)

    def test_padded_markers_do_not_normalize_search_or_consume_ambiguous_lines(self):
        body = "    line1 \t\r\n\tline2  "
        proposal = f"\t<<<<<<< SEARCH  \r\n{body}\r\n\t======= \r\nnew\r\n >>>>>>> REPLACE "
        self.assertEqual(extract_search_replace_old_text(proposal), body)
        for text in ("a\n=======\nb\n=======\na\n=======\nc",
                     "Heading\n=======\na\n=======\nAnother\n=======\nb"):
            self.assertEqual(classify_search_replace_failure(f"<<<<<<< SEARCH\n{text}\n>>>>>>> REPLACE"),
                             SearchReplaceParseErrorCode.MULTIPLE_SEPARATORS)

    def test_applies_one_exact_search_replace_block(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "app.py"
            target.write_text(
                "def answer():\n    return 41\n", encoding="utf-8", newline=""
            )
            executor = DeveloperEditExecutor(WorkspaceEditor(root))

            snapshot = executor.prepare("./workspace_repo/app.py")
            result = executor.apply(
                snapshot,
                search_replace_block("    return 41", "    return 42"),
                task_id="task-1.step-1",
            )

            self.assertEqual(result.status, EditStatus.APPLIED)
            self.assertEqual(snapshot.path, "app.py")
            self.assertEqual(
                target.read_text(encoding="utf-8"),
                "def answer():\n    return 42\n",
            )

    def test_rejects_malformed_or_multiple_blocks_without_writing(self) -> None:
        invalid_outputs = (
            f"Here is the edit:\n{search_replace_block('old', 'new')}",
            "<<<<<<< SEARCH\nold\n=======\nnew",
            (
                f"{search_replace_block('old', 'new')}\n"
                f"{search_replace_block('old', 'other')}"
            ),
        )
        for model_output in invalid_outputs:
            with self.subTest(model_output=model_output), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                target = root / "app.py"
                target.write_text("old\n", encoding="utf-8", newline="")
                executor = DeveloperEditExecutor(WorkspaceEditor(root))

                result = executor.apply(
                    executor.prepare("app.py"),
                    model_output,
                    task_id="task-1.step-1",
                )

                self.assertEqual(result.status, EditStatus.REJECTED)
                self.assertEqual(
                    result.error_code, EditErrorCode.INVALID_MODEL_RESPONSE
                )
                self.assertEqual(target.read_text(encoding="utf-8"), "old\n")

    def test_rejects_non_unique_search_text_without_writing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "items.txt"
            target.write_text("item one\nitem two\n", encoding="utf-8", newline="")
            executor = DeveloperEditExecutor(WorkspaceEditor(root))

            result = executor.apply(
                executor.prepare("items.txt"),
                search_replace_block("item", "entry"),
                task_id="task-1.step-1",
            )

            self.assertEqual(result.status, EditStatus.REJECTED)
            self.assertEqual(result.error_code, EditErrorCode.MATCH_AMBIGUOUS)
            self.assertEqual(
                target.read_text(encoding="utf-8"), "item one\nitem two\n"
            )

    def test_rejects_edit_if_file_changed_after_model_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "app.py"
            target.write_text("value = 1\n", encoding="utf-8", newline="")
            executor = DeveloperEditExecutor(WorkspaceEditor(root))
            snapshot = executor.prepare("app.py")
            target.write_text("value = 2\n", encoding="utf-8", newline="")

            result = executor.apply(
                snapshot,
                search_replace_block("value = 1", "value = 3"),
                task_id="task-1.step-1",
            )

            self.assertEqual(result.status, EditStatus.REJECTED)
            self.assertEqual(result.error_code, EditErrorCode.HASH_MISMATCH)
            self.assertEqual(target.read_text(encoding="utf-8"), "value = 2\n")

    def test_creates_missing_file_from_complete_model_output(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executor = DeveloperEditExecutor(WorkspaceEditor(root))

            result = executor.apply(
                executor.prepare("./workspace_repo/package/new.py"),
                "value = 42\n",
                task_id="task-1.step-1",
            )

            self.assertEqual(result.status, EditStatus.APPLIED)
            self.assertEqual(
                (root / "package/new.py").read_text(encoding="utf-8"),
                "value = 42\n",
            )

    def test_rejects_plan_path_outside_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executor = DeveloperEditExecutor(WorkspaceEditor(root))

            snapshot = executor.prepare("./workspace_repo/../secret.txt")
            result = executor.apply(
                snapshot, "exposed", task_id="task-1.step-1"
            )

            self.assertEqual(result.status, EditStatus.REJECTED)
            self.assertEqual(result.error_code, EditErrorCode.PATH_INVALID)
            self.assertFalse((root.parent / "secret.txt").exists())

    def test_classifies_search_replace_parse_failures_without_echoing_model_output(
        self,
    ) -> None:
        secret = "SECRET-CANARY-987654321"
        cases = (
            (
                SearchReplaceParseErrorCode.PSEUDO_TOOL_CALL,
                f"[UNTRUSTED TOOL CALL]\ncall_id: c1\ntool_name: get_raw_file_content\narguments: {secret}",
            ),
            (
                SearchReplaceParseErrorCode.EMPTY_RESPONSE,
                "   \n\t  ",
            ),
            (
                SearchReplaceParseErrorCode.MARKDOWN_FENCE,
                f"```diff\n{search_replace_block('old', secret)}\n```",
            ),
            (
                SearchReplaceParseErrorCode.MARKDOWN_FENCE,
                f"Here is the patch:\n```python\n{search_replace_block('old', secret)}\n```",
            ),
            (
                SearchReplaceParseErrorCode.MULTIPLE_BLOCKS,
                f"{search_replace_block('old', secret)}\n{search_replace_block('old', 'other')}",
            ),
            (
                SearchReplaceParseErrorCode.MISSING_MARKERS,
                f"<<<<<<< SEARCH\nold\n=======\n{secret}",
            ),
            (
                SearchReplaceParseErrorCode.MISSING_MARKERS,
                f"Just prose mentioning {secret} with no markers.",
            ),
            (
                SearchReplaceParseErrorCode.EXTRA_PROSE,
                f"Note {secret}:\n{search_replace_block('old', 'new')}",
            ),
            (
                SearchReplaceParseErrorCode.EXTRA_PROSE,
                f"{search_replace_block('old', 'new')}\nTrailing note {secret}",
            ),
            (
                SearchReplaceParseErrorCode.MULTIPLE_SEPARATORS,
                f"<<<<<<< SEARCH\nold\n=======\nmid {secret}\n=======\nnew\n>>>>>>> REPLACE",
            ),
            (
                SearchReplaceParseErrorCode.EMPTY_OLD_TEXT,
                f"<<<<<<< SEARCH\n\n=======\n{secret}\n>>>>>>> REPLACE",
            ),
            (
                SearchReplaceParseErrorCode.EMPTY_OLD_TEXT,
                f"<<<<<<< SEARCH\n=======\n{secret}\n>>>>>>> REPLACE",
            ),
            (
                SearchReplaceParseErrorCode.MALFORMED_BLOCK,
                f">>>>>>> REPLACE\nold\n=======\n{secret}\n<<<<<<< SEARCH",
            ),
        )
        for expected_subcode, model_output in cases:
            with (
                self.subTest(expected_subcode=expected_subcode, model_output=model_output),
                tempfile.TemporaryDirectory() as directory,
            ):
                root = Path(directory)
                target = root / "app.py"
                target.write_text("old\n", encoding="utf-8", newline="")
                executor = DeveloperEditExecutor(WorkspaceEditor(root))

                self.assertEqual(
                    classify_search_replace_failure(model_output),
                    expected_subcode,
                )

                apply_result = executor.apply(
                    executor.prepare("app.py"),
                    model_output,
                    task_id="task-1.step-1",
                )
                self.assertEqual(apply_result.status, EditStatus.REJECTED)
                self.assertEqual(
                    apply_result.error_code, EditErrorCode.INVALID_MODEL_RESPONSE
                )
                self.assertTrue(
                    apply_result.message.startswith(
                        "Expected exactly one complete SEARCH/REPLACE block and no prose."
                    )
                )
                self.assertIn(
                    f"[parse_subcode={expected_subcode.value}]",
                    apply_result.message,
                )
                self.assertNotIn(secret, apply_result.message)

                started = executor.begin("app.py")
                assert started.transaction is not None
                staged = executor.stage(
                    started.transaction,
                    model_output,
                    task_id="task-1.step-1",
                )
                self.assertFalse(staged.ok)
                assert staged.edit_result is not None
                self.assertEqual(staged.edit_result.status, EditStatus.REJECTED)
                self.assertEqual(
                    staged.edit_result.error_code,
                    EditErrorCode.INVALID_MODEL_RESPONSE,
                )
                self.assertIn(
                    f"[parse_subcode={expected_subcode.value}]",
                    staged.edit_result.message,
                )
                self.assertNotIn(secret, staged.edit_result.message)
                self.assertEqual(target.read_text(encoding="utf-8"), "old\n")

    def test_valid_block_containing_fence_or_marker_text_is_still_accepted(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "notes.md"
            target.write_text(
                "```txt\n[UNTRUSTED TOOL CALL]\nold\n```\n",
                encoding="utf-8",
                newline="",
            )
            executor = DeveloperEditExecutor(WorkspaceEditor(root))
            block = search_replace_block(
                "```txt\n[UNTRUSTED TOOL CALL]\nold\n```",
                "```txt\n[UNTRUSTED TOOL CALL]\nnew\n```",
            )

            self.assertIsNone(classify_search_replace_failure(block))
            result = executor.apply(
                executor.prepare("notes.md"),
                block,
                task_id="task-1.step-1",
            )
            self.assertEqual(result.status, EditStatus.APPLIED)
            self.assertEqual(
                target.read_text(encoding="utf-8"),
                "```txt\n[UNTRUSTED TOOL CALL]\nnew\n```\n",
            )

    def test_rejects_consecutive_separators_and_embedded_marker_lines(
        self,
    ) -> None:
        secret = "SECRET-EMBEDDED-MARKER-777"
        cases = (
            (
                SearchReplaceParseErrorCode.MULTIPLE_SEPARATORS,
                f"<<<<<<< SEARCH\nold\n=======\n=======\nnew {secret}\n>>>>>>> REPLACE",
            ),
            (
                SearchReplaceParseErrorCode.MULTIPLE_BLOCKS,
                f"<<<<<<< SEARCH\nold\n=======\nnew {secret}\n<<<<<<< SEARCH\nmore\n>>>>>>> REPLACE",
            ),
            (
                SearchReplaceParseErrorCode.MULTIPLE_BLOCKS,
                f"<<<<<<< SEARCH\nold\n=======\nnew {secret}\n>>>>>>> REPLACE\nmore\n>>>>>>> REPLACE",
            ),
            (
                SearchReplaceParseErrorCode.MULTIPLE_BLOCKS,
                f"<<<<<<< SEARCH\nold\n<<<<<<< SEARCH\n{secret}\n=======\nnew\n>>>>>>> REPLACE",
            ),
            (
                SearchReplaceParseErrorCode.MULTIPLE_BLOCKS,
                f"<<<<<<< SEARCH\nold\n>>>>>>> REPLACE\n{secret}\n=======\nnew\n>>>>>>> REPLACE",
            ),
        )
        for expected_subcode, model_output in cases:
            with (
                self.subTest(expected_subcode=expected_subcode, model_output=model_output),
                tempfile.TemporaryDirectory() as directory,
            ):
                root = Path(directory)
                target = root / "app.py"
                target.write_text("old\n", encoding="utf-8", newline="")
                executor = DeveloperEditExecutor(WorkspaceEditor(root))

                self.assertEqual(
                    classify_search_replace_failure(model_output),
                    expected_subcode,
                )

                apply_result = executor.apply(
                    executor.prepare("app.py"),
                    model_output,
                    task_id="task-1.step-1",
                )
                self.assertEqual(apply_result.status, EditStatus.REJECTED)
                self.assertEqual(
                    apply_result.error_code,
                    EditErrorCode.INVALID_MODEL_RESPONSE,
                )
                self.assertIn(
                    f"[parse_subcode={expected_subcode.value}]",
                    apply_result.message,
                )
                self.assertNotIn(secret, apply_result.message)

                started = executor.begin("app.py")
                assert started.transaction is not None
                staged = executor.stage(
                    started.transaction,
                    model_output,
                    task_id="task-1.step-1",
                )
                self.assertFalse(staged.ok)
                assert staged.edit_result is not None
                self.assertEqual(staged.edit_result.status, EditStatus.REJECTED)
                self.assertEqual(
                    staged.edit_result.error_code,
                    EditErrorCode.INVALID_MODEL_RESPONSE,
                )
                self.assertIn(
                    f"[parse_subcode={expected_subcode.value}]",
                    staged.edit_result.message,
                )
                self.assertNotIn(secret, staged.edit_result.message)
                self.assertEqual(target.read_text(encoding="utf-8"), "old\n")

    def test_accepts_empty_replacement_to_delete_lines_in_apply_and_stage(
        self,
    ) -> None:
        delete_block = "<<<<<<< SEARCH\nold line\n=======\n>>>>>>> REPLACE"
        self.assertIsNone(classify_search_replace_failure(delete_block))

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "app.py"
            target.write_text(
                "keep\nold line\nend\n", encoding="utf-8", newline=""
            )
            executor = DeveloperEditExecutor(WorkspaceEditor(root))

            started = executor.begin("app.py")
            assert started.transaction is not None
            staged = executor.stage(
                started.transaction,
                delete_block,
                task_id="task-1.step-1",
            )
            self.assertTrue(staged.ok, staged.edit_result)
            assert staged.transaction is not None
            self.assertEqual(staged.transaction.working_content, "keep\n\nend\n")
            committed = executor.commit(staged.transaction)
            self.assertEqual(committed.status, EditStatus.APPLIED)
            self.assertEqual(
                target.read_text(encoding="utf-8"), "keep\n\nend\n"
            )

        delete_with_newline = "<<<<<<< SEARCH\nold line\n\n=======\n>>>>>>> REPLACE"
        self.assertIsNone(classify_search_replace_failure(delete_with_newline))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "app.py"
            target.write_text(
                "keep\nold line\nend\n", encoding="utf-8", newline=""
            )
            executor = DeveloperEditExecutor(WorkspaceEditor(root))
            result = executor.apply(
                executor.prepare("app.py"),
                delete_with_newline,
                task_id="task-1.step-1",
            )
            self.assertEqual(result.status, EditStatus.APPLIED)
            self.assertEqual(target.read_text(encoding="utf-8"), "keep\nend\n")

    def test_extract_search_replace_old_text_keeps_strict_single_block_parsing(
        self,
    ) -> None:
        valid = search_replace_block("line_a\nline_b", "line_c")
        self.assertEqual(extract_search_replace_old_text(valid), "line_a\nline_b")

        invalid_samples = (
            "",
            "plain prose",
            f"```diff\n{valid}\n```",
            f"{valid}\n{valid}",
            "<<<<<<< SEARCH\n\n=======\nnew\n>>>>>>> REPLACE",
            f"Preface\n{valid}",
        )
        for sample in invalid_samples:
            with self.subTest(sample=sample):
                self.assertIsNone(extract_search_replace_old_text(sample))


if __name__ == "__main__":
    unittest.main()
