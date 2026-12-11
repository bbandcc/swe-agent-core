"""Complete structural view, excluding test and sensitive material."""
from pathlib import Path
from agent.evaluation.native_source_view import protected_component
from agent.workspace import WorkspaceAccessPolicy
from .profile import FULL_TREE, BASELINE, sha, check_deadline
from .export import capture, publish_files, ordinary_path


def hidden(name: str) -> bool:
    base=Path(name).name.casefold()
    return (protected_component(name) or WorkspaceAccessPolicy.default().is_protected(name)
            or 'properties' in name.casefold().split('/') or base=='conftest.py'
            or base.startswith('test_') or base.endswith('_test.py'))


def publish_view(source, destination, *, execution_deadline):
    check_deadline(execution_deadline)
    source=ordinary_path(source,existing=True,execution_deadline=execution_deadline)
    destination=ordinary_path(destination,existing=False,execution_deadline=execution_deadline)
    if (destination.exists() or source==destination or source in destination.parents or destination in source.parents
            or any(p.is_symlink() or p.is_junction() for root in (source,destination) for p in (root,*root.parents))):
        raise ValueError('fresh_disjoint_view_required')
    files,manifest=capture(source,execution_deadline=execution_deadline)
    if sha(manifest)!=FULL_TREE:
        raise ValueError('complete_base_identity')
    destination=publish_files({n:d for n,d in files.items() if not hidden(n)},destination,
                              execution_deadline=execution_deadline)
    if capture(source,execution_deadline=execution_deadline)!=(files,manifest):
        raise ValueError('base_changed_during_view')
    if sha(capture(destination,execution_deadline=execution_deadline)[1])!=BASELINE:
        raise ValueError('complete_model_baseline_identity')
    return destination
