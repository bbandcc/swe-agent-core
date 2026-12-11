"""Bounded canonical USTAR bytes only; no extraction or execution admission."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import stat
import tarfile

from agent.workspace import has_single_regular_file_link
from .export import ordinary_path
from .profile import check_deadline, sha

MAX_ENTRIES = 8192
MAX_FILE = 24 * 1024 * 1024
MAX_TOTAL = 160 * 1024 * 1024
MAX_ARCHIVE = MAX_TOTAL + MAX_ENTRIES * 1024 + tarfile.RECORDSIZE


@dataclass(frozen=True, slots=True)
class MaterialArchive:
    path: Path
    sha256: str
    size_bytes: int
    manifest_sha256: str


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('material_archive_manifest_duplicate')
        result[key] = value
    return result


def _expected(data, end):
    check_deadline(end)
    if type(data) is not bytes or len(data) > 1024 * 1024:
        raise ValueError('material_archive_manifest')
    manifest = json.loads(data, object_pairs_hook=_pairs)
    if type(manifest) is not dict or set(manifest) != {'source', 'deps', 'binary'}:
        raise ValueError('material_archive_manifest')
    members = {'manifest.json': sha(data)}
    for folder, files in manifest.items():
        if type(files) is not dict:
            raise ValueError('material_archive_manifest')
        members[folder] = None
        for name, identity in files.items():
            check_deadline(end)
            if (type(name) is not str or not name or '\\' in name or ':' in name
                    or PurePosixPath(name).is_absolute() or PurePosixPath(name).as_posix() != name
                    or any(p in ('', '.', '..') or any(ord(c) < 32 for c in p) for p in name.split('/'))
                    or type(identity) is not str or re.fullmatch('[0-9a-f]{64}', identity) is None):
                raise ValueError('material_archive_manifest_path')
            full = folder + '/' + name
            if full in members:
                raise ValueError('material_archive_manifest_path')
            members[full] = identity
            for parent in PurePosixPath(full).parents:
                if str(parent) != '.':
                    if members.get(str(parent)) is not None:
                        raise ValueError('material_archive_manifest_path')
                    members[str(parent)] = None
            if len(members) > MAX_ENTRIES:
                raise ValueError('material_archive_count')
    if len({name.casefold() for name in members}) != len(members):
        raise ValueError('material_archive_manifest_path')
    return members


def _header(name, directory, size):
    item = tarfile.TarInfo(name)
    item.type = tarfile.DIRTYPE if directory else tarfile.REGTYPE
    item.mode = 0o555 if directory else 0o444
    item.size = size
    return item.tobuf(format=tarfile.USTAR_FORMAT, encoding='utf-8', errors='strict')


def _stamp(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or getattr(info, 'st_file_attributes', 0) & 0x400):
        raise ValueError('material_archive_file')
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns,
            info.st_mode, info.st_nlink, getattr(info, 'st_file_attributes', 0))


def validate_material_archive(path, manifest_bytes, *, execution_deadline):
    """Validate an independently supplied DATA manifest; grants no native status."""
    end = execution_deadline
    expected = _expected(manifest_bytes, end)
    path = ordinary_path(path, existing=True, execution_deadline=end)
    if not has_single_regular_file_link(path) or path.stat().st_size > MAX_ARCHIVE:
        raise ValueError('material_archive_file')
    before = _stamp(path)
    total = 0
    identity = hashlib.sha256()
    with path.open('rb') as stream:
        def read(size):
            check_deadline(end)
            data = stream.read(size)
            check_deadline(end)
            if len(data) != size:
                raise ValueError('material_archive_truncated')
            identity.update(data)
            return data
        for name in sorted(expected):
            raw = read(512)
            try:
                item = tarfile.TarInfo.frombuf(raw, 'utf-8', 'strict')
                directory = expected[name] is None
                if (item.name != name or item.type != (tarfile.DIRTYPE if directory else tarfile.REGTYPE)
                        or item.size < 0 or item.size > MAX_FILE or directory and item.size != 0
                        or raw != _header(name, directory, item.size)):
                    raise ValueError('material_archive_member')
            except (tarfile.TarError, UnicodeError) as error:
                raise ValueError('material_archive_header') from error
            total += item.size
            if total > MAX_TOTAL:
                raise ValueError('material_archive_total')
            member_sha = hashlib.sha256()
            remaining = item.size
            while remaining:
                data = read(min(remaining, 1024 * 1024))
                member_sha.update(data)
                remaining -= len(data)
            if not directory and member_sha.hexdigest() != expected[name]:
                raise ValueError('material_archive_sha256')
            if any(read((-item.size) % 512)):
                raise ValueError('material_archive_padding')
        used = stream.tell()
        ending = ((used + 1024 + tarfile.RECORDSIZE - 1) // tarfile.RECORDSIZE) * tarfile.RECORDSIZE - used
        if any(read(ending)) or stream.read(1):
            raise ValueError('material_archive_trailing')
        check_deadline(end)
    after = _stamp(path)
    if before != after or not has_single_regular_file_link(path):
        raise ValueError('material_archive_changed')
    return MaterialArchive(path, identity.hexdigest(), after[2], sha(manifest_bytes))


def build_material_archive(root, destination, *, execution_deadline):
    """Seal only strictly validated fixed materials; partial failures grant nothing."""
    from .materials import validate_materials

    end = execution_deadline
    root = ordinary_path(root, existing=True, execution_deadline=end)
    destination = ordinary_path(destination, existing=False, execution_deadline=end)
    if (destination.exists() or root == destination or root in destination.parents
            or destination in root.parents):
        raise ValueError('fresh_disjoint_material_archive_required')
    manifest = validate_materials(root, execution_deadline=end, strict_layout=True)
    if {folder: len(files) for folder, files in manifest.items()} != {'source':266, 'deps':2494, 'binary':1510}:
        raise ValueError('fixed_material_archive_inventory')
    manifest_bytes = (root/'manifest.json').read_bytes()
    members = _expected(manifest_bytes, end)
    for name, identity in members.items():
        _header(name, identity is None, 0)  # Prove USTAR representability before writes.
        check_deadline(end)
    total = 0
    with destination.open('xb') as stream:
        def write(data):
            check_deadline(end)
            stream.write(data)
            check_deadline(end)
        for name in sorted(members):
            check_deadline(end)
            identity = members[name]
            data = b''
            if identity is not None:
                path = root/name
                before = _stamp(path)
                if before[2] > MAX_FILE or total + before[2] > MAX_TOTAL:
                    raise ValueError('material_archive_total')
                check_deadline(end)
                data = path.read_bytes()
                check_deadline(end)
                if _stamp(path) != before or len(data) != before[2] or sha(data) != identity:
                    raise ValueError('material_archive_source_changed')
                total += len(data)
            write(_header(name, identity is None, len(data)))
            for start in range(0, len(data), 1024*1024):
                write(data[start:start+1024*1024])
            write(b'\0' * ((-len(data)) % 512))
        write(b'\0' * 1024)
        write(b'\0' * ((-stream.tell()) % tarfile.RECORDSIZE))
    check_deadline(end)
    result = validate_material_archive(destination, manifest_bytes, execution_deadline=end)
    if validate_materials(root, execution_deadline=end, strict_layout=True) != manifest:
        raise ValueError('material_archive_source_changed')
    if (root/'manifest.json').read_bytes() != manifest_bytes:
        raise ValueError('material_archive_source_changed')
    check_deadline(end)
    return result
