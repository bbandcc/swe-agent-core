"""Fixed Xarray projection data; never installs or imports dependency code."""
import json
import os
import stat
from pathlib import Path
from agent.workspace import has_single_regular_file_link
from .profile import MATERIAL_MANIFEST, FULL_TREE, sha, check_deadline
from .export import capture, ordinary_path


def validate_materials(root, *, execution_deadline, strict_layout=False):
    """Validate complete inventories and bytes within a fixed 160MiB ceiling."""
    end=execution_deadline;root=ordinary_path(root,existing=True,execution_deadline=end)
    if strict_layout and {p.name for p in root.iterdir()}!={'source','deps','binary','manifest.json'}:
        raise ValueError('material_root_inventory')
    manifest_path=root/'manifest.json'
    if not has_single_regular_file_link(manifest_path) or manifest_path.stat().st_size>1024*1024:
        raise ValueError('material_manifest_layout')
    data=manifest_path.read_bytes();check_deadline(end)
    if sha(data)!=MATERIAL_MANIFEST:
        raise ValueError('fixed_material_manifest_identity')
    manifest=json.loads(data);total=0;entries=0
    def identity(metadata):
        return (metadata.st_dev,metadata.st_ino,metadata.st_size,metadata.st_mtime_ns,
                metadata.st_nlink,metadata.st_mode,getattr(metadata,'st_file_attributes',0))
    def metadata(path):
        check_deadline(end);value=path.lstat();check_deadline(end)
        if (stat.S_ISLNK(value.st_mode)
                or getattr(value,'st_file_attributes',0)&getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',0x400)):
            raise ValueError('linked_material_entry')
        return value
    for folder,expected in manifest.items():
        check_deadline(end);base=ordinary_path(root/folder,existing=True,execution_deadline=end)
        files={};directories=set();expected_directories={p.as_posix() for n in expected for p in Path(n).parents if p.as_posix()!='.'}
        def visit(parent,initial):
            # Only exact names in the pinned manifest are traversed. Each parent
            # is link-free and identity-checked around its complete traversal;
            # files retain independent before/after checks and full byte hashes.
            # This private caller-owned tree still excludes concurrent writers.
            nonlocal entries,total
            before=metadata(parent)
            if not stat.S_ISDIR(before.st_mode) or identity(before)!=identity(initial):
                raise ValueError('unsafe_material_path')
            with os.scandir(parent) as children:
                for entry in children:
                    check_deadline(end);entries+=1
                    if entries>8192:raise ValueError('material_entry_limit')
                    path=parent/entry.name;relative=path.relative_to(base).as_posix()
                    node=metadata(path)
                    if stat.S_ISDIR(node.st_mode):
                        if relative not in expected_directories:raise ValueError('complete_material_inventory_identity')
                        directories.add(relative);visit(path,node);continue
                    if relative not in expected:raise ValueError('complete_material_inventory_identity')
                    if not stat.S_ISREG(node.st_mode) or node.st_nlink!=1:raise ValueError('unsafe_material_file')
                    total+=node.st_size
                    if total>160*1024*1024 or node.st_size>24*1024*1024:raise ValueError('material_size_limit')
                    value=path.read_bytes();after=metadata(path)
                    if identity(node)!=identity(after) or len(value)!=node.st_size:raise ValueError('material_changed')
                    files[relative]=sha(value)
            if identity(before)!=identity(metadata(parent)):raise ValueError('material_changed')
        visit(base,metadata(base))
        if files!=expected or directories!=expected_directories:
            raise ValueError('complete_material_inventory_identity')
    if sha(capture(root/'source',execution_deadline=end)[1])!=FULL_TREE:
        raise ValueError('complete_base_identity')
    check_deadline(end)
    return manifest


def copy_materials(source,destination,*,execution_deadline):
    """Copy only fixed manifest data; outer author files are never published."""
    end=execution_deadline;manifest=validate_materials(source,execution_deadline=end)
    source=ordinary_path(source,existing=True,execution_deadline=end)
    destination=ordinary_path(destination,existing=False,execution_deadline=end)
    if destination.exists() or source==destination or source in destination.parents or destination in source.parents:
        raise ValueError('fresh_disjoint_materials_required')
    destination.mkdir();check_deadline(end)
    for folder,expected in manifest.items():
        for name,digest in expected.items():
            check_deadline(end);data=(source/folder/name).read_bytes();check_deadline(end)
            if sha(data)!=digest:raise ValueError('material_changed')
            target=destination/folder/name;target.parent.mkdir(parents=True,exist_ok=True);check_deadline(end)
            with target.open('xb') as stream:stream.write(data)
            check_deadline(end)
    with (destination/'manifest.json').open('xb') as stream:stream.write((source/'manifest.json').read_bytes())
    validate_materials(source,execution_deadline=end)
    validate_materials(destination,execution_deadline=end,strict_layout=True)
    return destination
