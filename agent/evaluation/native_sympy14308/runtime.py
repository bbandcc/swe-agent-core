"""Python 3.6-compatible helpers for the pinned SymPy guest."""
import base64
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import signal
import subprocess
import tarfile


WORK = Path('/tmp/work')
LIMIT = 4 * 1024 * 1024
ARGV = ('bin/test', '-C', '--verbose', 'sympy/printing/pretty/tests/test_pretty.py', 'sympy/vector/tests/test_printing.py')
WHEEL_NAME = 'mpmath-1.3.0-py3-none-any.whl'
ARCHIVE_HASH = '7bfaa4da3f78d334db75bfbd4d8d373e767be729fe53af3bdba0b6c05bc88615'
WHEEL_HASH = 'a0b2b9fe80bbcd81a6647ff13108738cfb482d481d826cc0e02f5b35e5c88d2c'
PATCH_HASH = '3df30a37bf95d292040bc0ade3b9502a3ca8215b275af1aee82e1f786a4c62e2'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def validate_status(text):
    facts = dict(line.split(':', 1) for line in text.splitlines() if ':' in line)
    return (all(facts[key].split() == ['65534'] * 4 for key in ('Uid', 'Gid'))
            and facts['Groups'].split() in ([], ['65534']) and facts['NoNewPrivs'].strip() == '1'
            and all(int(facts['Cap' + name], 16) == 0 for name in ('Inh', 'Prm', 'Eff', 'Bnd', 'Amb')))


def valid_edit_path(name):
    if not isinstance(name, str) or not re.fullmatch(r'sympy/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+\.py', name):
        return False
    parts = name.lower().split('/')
    leaf = parts[-1]
    return (not any(part in ('tests', 'testing', '__pycache__') for part in parts)
            and leaf != 'conftest.py' and not leaf.startswith('test_') and not leaf.endswith('_test.py'))


def unpack(path):
    with tarfile.open(str(path), 'r:') as archive:
        names = set()
        total = 0
        WORK.mkdir()
        for member in archive:
            name = PurePosixPath(member.name)
            key = member.name.lower()
            total += member.size
            if (not member.isfile() or name.is_absolute() or str(name) != member.name or not name.parts
                    or any(part in ('.git', '..') for part in name.parts) or key in names
                    or total > 64 * 1024**2 or len(names) >= 4096):
                raise ValueError('Unsafe SymPy source archive member')
            names.add(key)
            file = WORK.joinpath(*name.parts)
            file.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(member) as body, file.open('xb') as output:
                data = body.read(member.size+1)
                if len(data) != member.size:
                    raise ValueError('Truncated SymPy source archive member')
                output.write(data)


def apply_edits(rows):
    if type(rows) is not list or len(rows) > 64:
        raise ValueError('Invalid SymPy edit count')
    changes, seen, total = [], set(), 0
    for row in rows:
        if type(row) is not dict or set(row) != {'path','before','after','content'} or not valid_edit_path(row['path']):
            raise ValueError('Invalid SymPy edit')
        path = WORK / row['path']
        key = row['path'].lower()
        if key in seen or not path.is_file() or path.resolve() != path or path.stat().st_nlink != 1:
            raise ValueError('Invalid existing SymPy edit target')
        seen.add(key)
        before = path.read_bytes()
        after = base64.b64decode(row['content'], validate=True)
        total += len(before)+len(after)
        if total > 256*1024 or before == after or digest(before) != row['before'] or digest(after) != row['after']:
            raise ValueError('Invalid SymPy edit byte identity')
        changes.append((path, after))
    for path, data in changes:
        path.write_bytes(data)
    return {path.relative_to(WORK).as_posix(): digest(body) for path, body in changes}


def run(argv, log, timeout):
    with Path('/tmp/'+log+'.stdout').open('xb') as out, Path('/tmp/'+log+'.stderr').open('xb') as err:
        child = subprocess.Popen(argv, cwd=str(WORK), stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                 start_new_session=True, shell=False)
        try:
            return child.wait(timeout=timeout)
        finally:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait(timeout=3)
