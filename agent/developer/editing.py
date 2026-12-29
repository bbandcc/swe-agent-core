"""Translate untrusted Developer model output into deterministic workspace edits."""

from dataclasses import dataclass
from enum import Enum
import os
import re

from agent.editing import (
    EditErrorCode,
    EditOperation,
    EditProposal,
    EditResult,
    EditStatus,
    RecoveryReconciler,
    RecoveryResult,
    WriteIntent,
    TransactionResult,
    WorkspaceEditor,
    WorkspaceSnapshot,
    WorkspaceTransaction,
)
from agent.workspace import canonical_workspace_relative_path

_SEARCH = "<<<<<<< SEARCH"
_SEPARATOR = "======="
_REPLACE = ">>>>>>> REPLACE"
_INVALID_BLOCK_MESSAGE = (
    "Expected exactly one complete SEARCH/REPLACE block and no prose."
)
_FENCE_LINE_RE = re.compile(r"(?m)^[ \t]*(?:```|~~~)")


class SearchReplaceParseErrorCode(str, Enum):
    """Secret-free deterministic subcodes for rejected SEARCH/REPLACE output."""

    PSEUDO_TOOL_CALL = "pseudo_tool_call"
    EMPTY_RESPONSE = "empty_response"
    MARKDOWN_FENCE = "markdown_fence"
    MULTIPLE_BLOCKS = "multiple_blocks"
    MISSING_MARKERS = "missing_markers"
    EXTRA_PROSE = "extra_prose"
    MULTIPLE_SEPARATORS = "multiple_separators"
    EMPTY_OLD_TEXT = "empty_old_text"
    MALFORMED_BLOCK = "malformed_block"


@dataclass(frozen=True, slots=True)
class _SearchReplaceBlock:
    old_text: str
    new_text: str


class DeveloperEditExecutor:
    """Prepare and apply one model-proposed change within a workspace."""

    def __init__(self, editor: WorkspaceEditor) -> None:
        self._editor = editor

    def prepare(self, plan_path: str) -> WorkspaceSnapshot:
        relative_path = _workspace_relative_path(plan_path)
        if relative_path is None:
            return WorkspaceSnapshot(
                path=plan_path,
                exists=False,
                error_code=EditErrorCode.PATH_INVALID,
                message="The implementation plan path must stay inside workspace_repo.",
            )
        return self._editor.snapshot(relative_path)

    def canonical_plan_path(self, plan_path: str) -> str | None:
        """Return the canonical comparison key for one plan-controlled path."""
        return canonical_plan_path(plan_path)

    def check_write(self, plan_path: str) -> EditResult | None:
        """Authorize a plan target before Developer model work begins."""
        relative_path = _workspace_relative_path(plan_path)
        if relative_path is None:
            return EditResult(
                status=EditStatus.REJECTED,
                path=plan_path,
                error_code=EditErrorCode.PATH_INVALID,
                message=(
                    "The implementation plan path must stay inside "
                    "workspace_repo."
                ),
            )
        return self._editor.check_write(relative_path)

    def begin(self, plan_path: str) -> TransactionResult:
        relative_path = _workspace_relative_path(plan_path)
        if relative_path is None:
            return TransactionResult(
                edit_result=EditResult(
                    status=EditStatus.REJECTED,
                    path=plan_path,
                    error_code=EditErrorCode.PATH_INVALID,
                    message=(
                        "The implementation plan path must stay inside "
                        "workspace_repo."
                    ),
                )
            )
        return self._editor.begin(relative_path)

    def stage(
        self,
        transaction: WorkspaceTransaction,
        model_output: str,
        *,
        task_id: str,
    ) -> TransactionResult:
        if not transaction.existed and not transaction.task_ids:
            proposal = EditProposal(
                task_id=task_id,
                path=transaction.path,
                operation=EditOperation.CREATE,
                new_text=model_output,
            )
        else:
            block, parse_error = _parse_search_replace_block_with_error(
                model_output
            )
            if block is None:
                assert parse_error is not None
                return TransactionResult(
                    edit_result=EditResult(
                        status=EditStatus.REJECTED,
                        path=transaction.path,
                        error_code=EditErrorCode.INVALID_MODEL_RESPONSE,
                        message=_invalid_model_response_message(parse_error),
                        before_hash=transaction.base_hash,
                        task_ids=(*transaction.task_ids, task_id),
                    )
                )
            proposal = EditProposal(
                task_id=task_id,
                path=transaction.path,
                operation=EditOperation.EDIT,
                base_hash=transaction.base_hash,
                old_text=block.old_text,
                new_text=block.new_text,
            )
        return self._editor.stage(transaction, proposal)

    def commit(self, transaction: WorkspaceTransaction) -> EditResult:
        return self._editor.commit(transaction)

    def reconcile(
        self, transaction: WorkspaceTransaction, intent: WriteIntent
    ) -> RecoveryResult:
        """Compare a durable write intent with the live file without writing."""
        return RecoveryReconciler(self._editor).reconcile(transaction, intent)

    def apply(
        self, snapshot: WorkspaceSnapshot, model_output: str, *, task_id: str
    ) -> EditResult:
        if snapshot.error_code is not None:
            return EditResult(
                status=EditStatus.REJECTED,
                path=snapshot.path,
                error_code=snapshot.error_code,
                message=snapshot.message,
                before_hash=snapshot.content_hash,
                task_ids=(task_id,),
            )
        if not snapshot.exists:
            return self._editor.apply(
                EditProposal(
                    task_id=task_id,
                    path=snapshot.path,
                    operation=EditOperation.CREATE,
                    new_text=model_output,
                )
            )

        block, parse_error = _parse_search_replace_block_with_error(
            model_output
        )
        if block is None:
            assert parse_error is not None
            return EditResult(
                status=EditStatus.REJECTED,
                path=snapshot.path,
                error_code=EditErrorCode.INVALID_MODEL_RESPONSE,
                message=_invalid_model_response_message(parse_error),
                before_hash=snapshot.content_hash,
                task_ids=(task_id,),
            )
        return self._editor.apply(
            EditProposal(
                task_id=task_id,
                path=snapshot.path,
                operation=EditOperation.EDIT,
                base_hash=snapshot.content_hash,
                old_text=block.old_text,
                new_text=block.new_text,
            )
        )


def _workspace_relative_path(plan_path: str) -> str | None:
    relative = canonical_workspace_relative_path(plan_path, allow_root=False)
    if relative is None:
        return None
    return relative


def canonical_plan_path(plan_path: str) -> str | None:
    """Return the S1 platform-aware identity for a plan-controlled path."""
    relative_path = _workspace_relative_path(plan_path)
    if relative_path is None:
        return None
    return os.path.normcase(relative_path.replace("/", os.sep))


def _invalid_model_response_message(
    subcode: SearchReplaceParseErrorCode,
) -> str:
    return f"{_INVALID_BLOCK_MESSAGE} [parse_subcode={subcode.value}]"


def classify_search_replace_failure(
    model_output: str,
) -> SearchReplaceParseErrorCode | None:
    """Return a secret-free parse failure subcode, or None when output is valid."""
    block, subcode = _parse_search_replace_block_with_error(model_output)
    if block is not None:
        return None
    return subcode


def extract_search_replace_old_text(model_output: str) -> str | None:
    """Return strictly parsed SEARCH text, or None if output is not a valid block."""
    block = _parse_search_replace_block(model_output)
    return None if block is None else block.old_text


def _parse_search_replace_block(model_output: str) -> _SearchReplaceBlock | None:
    if not isinstance(model_output, str):
        return None
    # Compare markers separately. Preserve even mixed line endings in the body.
    lines = model_output.strip(" \t\r\n").splitlines(keepends=True)
    markers = [line.strip(" \t\r\n") for line in lines]
    if not markers or markers[0] != _SEARCH or markers[-1] != _REPLACE:
        return None
    if markers.count(_SEARCH) != 1 or markers.count(_REPLACE) != 1:
        return None

    separators = [i for i, marker in enumerate(markers) if marker == _SEPARATOR]
    if len(separators) % 2 != 1:
        return None
    middle = len(separators) // 2
    sep_idx = separators[middle]
    # Only mirrored, unchanged RST heading/underline pairs disambiguate extra
    # separators. Never guess a boundary by trying edits against the file.
    for left, right in zip(separators[:middle], separators[middle + 1:], strict=True):
        if (left < 2 or right <= sep_idx + 1
                or len(markers[left - 1]) != len(_SEPARATOR)
                or not any(char.isalpha() for char in markers[left - 1])
                or lines[left - 1:left + 1] != lines[right - 1:right + 1]):
            return None

    def body(parts):
        return re.sub(r"(?:\r\n|\r|\n)\Z", "", "".join(parts))

    old_text = body(lines[1:sep_idx])
    if not old_text:
        return None
    new_text = body(lines[sep_idx + 1 : -1])
    return _SearchReplaceBlock(old_text=old_text, new_text=new_text)


def _parse_search_replace_block_with_error(
    model_output: str,
) -> tuple[_SearchReplaceBlock | None, SearchReplaceParseErrorCode | None]:
    block = _parse_search_replace_block(model_output)
    if block is not None:
        return block, None
    return None, _classify_invalid_search_replace_output(model_output)


def _classify_invalid_search_replace_output(
    model_output: str,
) -> SearchReplaceParseErrorCode:
    if not isinstance(model_output, str):
        return SearchReplaceParseErrorCode.MALFORMED_BLOCK
    normalized = model_output.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return SearchReplaceParseErrorCode.EMPTY_RESPONSE
    if "[UNTRUSTED TOOL CALL]" in normalized.upper():
        return SearchReplaceParseErrorCode.PSEUDO_TOOL_CALL

    lines = [line.strip(" \t") for line in normalized.split("\n")]
    has_outer_block = (
        len(lines) >= 2 and lines[0] == _SEARCH and lines[-1] == _REPLACE
    )
    if normalized.startswith(("```", "~~~")) or (
        not has_outer_block and _FENCE_LINE_RE.search(normalized) is not None
    ):
        return SearchReplaceParseErrorCode.MARKDOWN_FENCE

    search_count = sum(1 for line in lines if line == _SEARCH)
    sep_count = sum(1 for line in lines if line == _SEPARATOR)
    replace_count = sum(1 for line in lines if line == _REPLACE)

    if search_count > 1 or replace_count > 1:
        return SearchReplaceParseErrorCode.MULTIPLE_BLOCKS
    if search_count == 0 or sep_count == 0 or replace_count == 0:
        return SearchReplaceParseErrorCode.MISSING_MARKERS

    search_idx = lines.index(_SEARCH)
    replace_idx = lines.index(_REPLACE)
    if search_idx > replace_idx:
        return SearchReplaceParseErrorCode.MALFORMED_BLOCK
    if lines[0] != _SEARCH or lines[-1] != _REPLACE:
        return SearchReplaceParseErrorCode.EXTRA_PROSE
    if sep_count > 1:
        return SearchReplaceParseErrorCode.MULTIPLE_SEPARATORS

    sep_idx = lines.index(_SEPARATOR)
    old_lines = lines[1:sep_idx]
    if not old_lines or "\n".join(old_lines) == "":
        return SearchReplaceParseErrorCode.EMPTY_OLD_TEXT
    return SearchReplaceParseErrorCode.MALFORMED_BLOCK
