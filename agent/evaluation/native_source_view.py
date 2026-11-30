"""Complete structural byte view; never select files using evaluator answers."""
import os
import math
import time
from pathlib import Path
from agent.evaluation.repository_observer import capture_tree
from agent.workspace import WorkspaceAccessPolicy,WorkspacePathResolver,has_single_regular_file_link
class SourceViewDeadlineExpired(ValueError):
    """The caller's absolute end expired; wrappers retain task-specific codes."""


def check_deadline(end):
    if type(end) not in (int,float) or not math.isfinite(end):
        raise ValueError('finite_source_view_deadline_required')
    if time.monotonic()>=end:raise SourceViewDeadlineExpired('source_view_deadline')


def protected_component(name):
    parts=name.casefold().split('/')
    return any(p in ('testing','tests','.git','__pycache__','.pytest_cache','.mypy_cache','.ruff_cache')
        or p.endswith('.egg-info') for p in parts) or name.casefold().endswith(('.pyc','.pyo'))


def _capture(source,end):
    check_deadline(end);resolver=WorkspacePathResolver(source);files={};directories=[];seen=set();count=0;total=0
    denied=lambda name:protected_component(name) or WorkspaceAccessPolicy.default().is_protected(name)
    for parent,dirs,names in os.walk(source,followlinks=False):
        check_deadline(end)
        dirs[:]=sorted(d for d in dirs if not denied((Path(parent)/d).relative_to(source).as_posix()))
        for name in dirs+sorted(names):
            check_deadline(end);path=Path(parent)/name;relative=path.relative_to(source).as_posix()
            if denied(relative):continue
            count+=1
            if count>4096 or relative.casefold() in seen:raise ValueError('view_entry_limit_or_alias')
            seen.add(relative.casefold())
            if path.is_symlink() or path.is_junction():raise ValueError('linked_view_source')
            if path.is_dir():
                if not resolver.resolve_directory(relative,allow_absolute=False).ok:raise ValueError('unsafe_view_path')
                directories.append(relative);continue
            if not has_single_regular_file_link(path) or not resolver.resolve_file(relative,allow_absolute=False).ok:
                raise ValueError('unsafe_view_file')
            before=path.stat();total+=before.st_size
            if total>64*1024*1024:raise ValueError('view_byte_limit')
            data=path.read_bytes();after=path.stat();check_deadline(end)
            identity=lambda s:(s.st_dev,s.st_ino,s.st_nlink,s.st_size,s.st_mtime_ns)
            if identity(before)!=identity(after) or len(data)!=before.st_size:raise ValueError('view_source_changed')
            files[relative]=data
    check_deadline(end);return files,tuple(sorted(directories))


def publish_view(source,destination,*,execution_deadline):
    check_deadline(execution_deadline);source=Path(source).absolute();destination=Path(destination).absolute()
    if (destination.exists() or source==destination or source in destination.parents
            or any(p.is_symlink() or p.is_junction() for r in (source,destination) for p in (r,*r.parents))):
        raise ValueError('fresh_disjoint_view_required')
    source=source.resolve(strict=True);files,directories=_capture(source,execution_deadline)
    check_deadline(execution_deadline);destination.mkdir();check_deadline(execution_deadline)
    for name in directories:
        check_deadline(execution_deadline);(destination/name).mkdir(parents=True,exist_ok=True)
        check_deadline(execution_deadline)
    resolver=WorkspacePathResolver(destination)
    for name,data in files.items():
        check_deadline(execution_deadline);resolved=resolver.resolve_file(name,must_exist=False,allow_absolute=False)
        if not resolved.ok:raise ValueError('unsafe_view_destination')
        # Resolver canonicalizes Windows spelling; published byte manifests keep source spelling.
        target=destination/name;target.parent.mkdir(parents=True,exist_ok=True);check_deadline(execution_deadline)
        with target.open('xb') as stream:stream.write(data)
        check_deadline(execution_deadline)
    if _capture(source,execution_deadline)!=(files,directories):raise ValueError('source_changed_during_view')
    capture_tree(destination);check_deadline(execution_deadline)
    return destination
