"""Exact BASE byte materialization, without importing repository code."""
import base64
import os
from pathlib import Path, PurePosixPath
import re
from agent.workspace import WorkspacePathResolver, canonical_workspace_relative_path
from agent.evaluation.repository_observer import capture_tree
from .profile import SOURCE, FULL_TREE, sha, encoded, check_deadline


def capture(root, *, execution_deadline):
    """Bracket bounded shared captures; a blocked syscall is not preempted."""
    check_deadline(execution_deadline)
    files, manifest = capture_tree(root)
    check_deadline(execution_deadline)
    return files, manifest



def ordinary_path(path, *, existing, execution_deadline):
    """Reject reparse ancestors before resolving lexical and filesystem aliases."""
    check_deadline(execution_deadline)
    path=Path(path).absolute()
    for ancestor in (path,*path.parents):
        check_deadline(execution_deadline)
        if ancestor.is_symlink() or ancestor.is_junction():
            raise ValueError('linked_material_path')
    path=Path(os.path.normcase(str(path.resolve(strict=existing))))
    check_deadline(execution_deadline)
    return path


def publish_files(files, destination, *, execution_deadline):
    """Publish only validated names to a fresh ordinary directory."""
    check_deadline(execution_deadline)
    destination = ordinary_path(destination, existing=False, execution_deadline=execution_deadline)
    if destination.exists() or any(p.is_symlink() or p.is_junction() for p in (destination, *destination.parents)):
        raise ValueError('fresh_ordinary_destination_required')
    destination.mkdir()
    check_deadline(execution_deadline)
    resolver = WorkspacePathResolver(destination)
    for name, data in files.items():
        check_deadline(execution_deadline)
        if not resolver.resolve_file(name, must_exist=False, allow_absolute=False).ok:
            raise ValueError('source_escape')
        target = destination/name
        target.parent.mkdir(parents=True, exist_ok=True)
        check_deadline(execution_deadline)
        with target.open('xb') as stream:
            stream.write(data)
        check_deadline(execution_deadline)
    return destination


def materialize_export(payload, destination, *, execution_deadline):
    """Accept exactly the fixed 266-file BASE; no extra or missing paths."""
    check_deadline(execution_deadline)
    if (type(payload) is not dict or set(payload) != {'files', 'tree_sha256'}
            or payload['tree_sha256'] != SOURCE or type(payload['files']) is not list
            or len(payload['files']) != 266):
        raise ValueError('source_identity')
    files = {}; seen = set(); total = 0
    for item in payload['files']:
        check_deadline(execution_deadline)
        if type(item) is not list or len(item) != 2:
            raise ValueError('source_entry')
        name, value = item
        if (type(name) is not str or not 0 < len(name) <= 4096 or '\\' in name
                or canonical_workspace_relative_path(name) is None or name == '.'
                or PurePosixPath(name).as_posix() != name or name.casefold() in seen
                or any(p.endswith(('.', ' ')) or re.fullmatch(r'(?i:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?',p)
                       or any(ord(c)<32 or 0xd800<=ord(c)<=0xdfff or c in '<>:"|?*' for c in p)
                       for p in name.split('/'))
                or type(value) is not str or len(value)>8*1024*1024):
            raise ValueError('source_path')
        try:
            data=base64.b64decode(value, validate=True)
        except (ValueError,TypeError) as error:
            raise ValueError('source_encoding') from error
        check_deadline(execution_deadline)
        total += len(data)
        if total > 64*1024*1024:
            raise ValueError('source_size')
        files[name]=data; seen.add(name.casefold())
    rows=[[n,len(d),sha(d)] for n,d in sorted(files.items())]
    if sha(encoded(rows)) != SOURCE:
        raise ValueError('source_digest')
    destination=publish_files(files,destination,execution_deadline=execution_deadline)
    if sha(capture(destination,execution_deadline=execution_deadline)[1]) != FULL_TREE:
        raise ValueError('complete_base_identity')
    return destination
