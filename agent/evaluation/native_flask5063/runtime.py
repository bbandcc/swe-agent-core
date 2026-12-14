"""Flask 5063 Linux observer helpers, usable by the isolated guest."""
import base64
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess


DEPENDENCIES = {'setuptools': '75.1.0', 'Werkzeug': '2.3.7', 'Jinja2': '3.1.2', 'itsdangerous': '2.1.2',
                'click': '8.1.3', 'MarkupSafe': '2.1.1', 'pytest': '7.3.0'}
LIMIT = 4 * 1024 * 1024
WORK = Path('/tmp/work')


def digest(data):
    return sha256(data).hexdigest()


def validate_status(text):
    facts = dict(line.split(':', 1) for line in text.splitlines() if ':' in line)
    return (all(facts[key].split() == ['65534'] * 4 for key in ('Uid', 'Gid'))
            and facts['Groups'].split() in ([], ['65534']) and facts['NoNewPrivs'].strip() == '1'
            and all(int(facts['Cap' + name], 16) == 0 for name in ('Inh', 'Prm', 'Eff', 'Bnd', 'Amb')))


def tree(root):
    rows = []
    total = 0
    for parent, directories, names in os.walk(root, followlinks=False):
        directories[:] = sorted(name for name in directories if name != '.git')
        if any((Path(parent) / name).is_symlink() for name in directories):
            raise ValueError('Linked Flask directory')
        for name in sorted(names):
            path = Path(parent) / name
            info = path.lstat()
            total += info.st_size
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or len(rows) >= 4096
                    or total > 64 * 1024**2):
                raise ValueError('Invalid Flask source member')
            body = path.read_bytes()
            if len(body) != info.st_size:
                raise ValueError('Flask source member changed')
            rows.append([path.relative_to(root).as_posix(), len(body), digest(body)])
    return digest(json.dumps(sorted(rows), separators=(',', ':')).encode())


def apply_delta(rows):
    """Preflight every edit before writing to the container's private tree."""
    if type(rows) is not list or len(rows) > 64:
        raise ValueError('Invalid Flask edit count')
    staged = {}
    seen = set()
    total = 0
    for row in rows:
        if type(row) is not dict or set(row) != {'path', 'before', 'after', 'content'}:
            raise ValueError('Invalid Flask edit')
        name = row['path']
        if type(name) is not str or re.fullmatch(r'src/flask/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+\.py', name) is None:
            raise ValueError('Invalid Flask edit path')
        parts = name.casefold().split('/')
        leaf = parts[-1]
        path = WORK / name
        if (name.casefold() in seen or any(p in ('tests', 'testing', '__pycache__') for p in parts)
                or leaf == 'conftest.py' or leaf.startswith('test_') or leaf.endswith('_test.py')
                or path.resolve(strict=True) != path or not path.is_file() or path.stat().st_nlink != 1):
            raise ValueError('Invalid existing Flask edit target')
        seen.add(name.casefold())
        before = path.read_bytes()
        after = base64.b64decode(row['content'], validate=True)
        total += len(before) + len(after)
        if total > 256 * 1024 or before == after or digest(before) != row['before'] or digest(after) != row['after']:
            raise ValueError('Invalid Flask edit byte identity')
        staged[path] = after
    for path, data in staged.items():
        path.write_bytes(data)
    return {path.relative_to(WORK).as_posix(): digest(data) for path, data in staged.items()}


def run(argv, label, timeout):
    with Path(f'/tmp/{label}.stdout').open('xb') as output, Path(f'/tmp/{label}.stderr').open('xb') as error:
        child = subprocess.Popen(argv, cwd=WORK, stdin=subprocess.DEVNULL, stdout=output, stderr=error,
                                 start_new_session=True, shell=False)
        try:
            return child.wait(timeout=timeout)
        finally:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait(timeout=3)
