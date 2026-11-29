"""Plan validation with safe diagnostics; no model paths or file content returned."""
from dataclasses import dataclass
from pathlib import Path

from agent.common.entities import ImplementationPlan, PlanStatus
from agent.evaluation.repository_candidate import CandidatePolicy
from agent.workspace import (
    WorkspaceAccessPolicy, WorkspacePathResolver, canonical_workspace_relative_path,
    has_single_regular_file_link,
)


@dataclass(frozen=True, slots=True)
class RepositoryPlanValidation:
    allowed: bool
    reason_code: str | None = None
    # Zero-based model task position; None for plan-level errors or success.
    task_index: int | None = None


def validate_repository_plan(plan, workspace_root: Path, policy: CandidatePolicy,
                             access_policy: WorkspaceAccessPolicy | None = None) -> RepositoryPlanValidation:
    """Keep the original trusted scope rules and return only fixed reason codes.

    The first rejection wins. Codes and zero-based task indexes are safe to
    persist; raw paths, exception text, atomic instructions and bytes are not
    returned. Filesystem errors remain a rejection, separately from edit scope.
    Concurrent namespace changes retain the original data-only limitations.
    """
    if type(plan) is not ImplementationPlan:
        return RepositoryPlanValidation(False, 'plan_type')
    if plan.status is not PlanStatus.READY:
        return RepositoryPlanValidation(False, 'plan_status')
    if not 1 <= len(plan.tasks) <= 32:
        return RepositoryPlanValidation(False, 'plan_task_count')
    access = access_policy or WorkspaceAccessPolicy(hidden_paths=policy.protected_paths)
    protected = WorkspaceAccessPolicy(hidden_paths=policy.protected_paths)
    immutable = WorkspaceAccessPolicy(hidden_paths=policy.immutable_paths)
    resolver = WorkspacePathResolver(workspace_root)
    seen = set()
    index = None
    try:
        for index, task in enumerate(plan.tasks):
            path = canonical_workspace_relative_path(task.file_path, allow_root=False)
            if path is None or any(ord(c) < 32 or ord(c) == 127 for c in path):
                return RepositoryPlanValidation(False, 'invalid_path', index)
            if path in seen:
                return RepositoryPlanValidation(False, 'duplicate_path', index)
            if not access.check_write(path).allowed:
                return RepositoryPlanValidation(False, 'access_denied', index)
            if protected.is_protected(path):
                return RepositoryPlanValidation(False, 'protected_path', index)
            if immutable.is_protected(path):
                return RepositoryPlanValidation(False, 'immutable_path', index)
            if not any(p == '.' or path == p or path.startswith(p+'/') for p in policy.editable_prefixes):
                return RepositoryPlanValidation(False, 'edit_scope', index)
            if not 1 <= len(task.atomic_tasks) <= 32:
                return RepositoryPlanValidation(False, 'atomic_task_count', index)
            if not all(step.atomic_task.strip() for step in task.atomic_tasks):
                return RepositoryPlanValidation(False, 'empty_atomic_task', index)
            resolved = resolver.resolve_file(path, must_exist=False, allow_absolute=False)
            if not resolved.ok:
                return RepositoryPlanValidation(False, 'path_resolution', index)
            if resolved.path.exists():
                if not has_single_regular_file_link(resolved.path):
                    return RepositoryPlanValidation(False, 'unsupported_file', index)
                if resolved.path.stat().st_size > policy.max_changed_bytes:
                    return RepositoryPlanValidation(False, 'file_size_limit', index)
                data = resolved.path.read_bytes()
                if len(data) > policy.max_changed_bytes:
                    return RepositoryPlanValidation(False, 'file_size_limit', index)
                if b'\0' in data:
                    return RepositoryPlanValidation(False, 'binary_file', index)
                try:
                    data.decode('utf-8')
                except UnicodeDecodeError:
                    return RepositoryPlanValidation(False, 'file_encoding', index)
            seen.add(path)
    except OSError:
        return RepositoryPlanValidation(False, 'filesystem_error', index)
    except UnicodeError:
        return RepositoryPlanValidation(False, 'encoding_error', index)
    except ValueError:
        return RepositoryPlanValidation(False, 'validation_error', index)
    return RepositoryPlanValidation(True)
