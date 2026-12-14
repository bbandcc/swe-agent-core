"""Execute the fixed Flask test selection in a private, disconnected container."""
import importlib.metadata
import json
import os
from pathlib import Path
import resource
import shutil
import signal
import sys


TRUSTED = Path('/trusted')
sys.path.insert(0, str(TRUSTED))
from fixed_runtime import DEPENDENCIES, LIMIT, WORK, apply_delta, digest, run, tree, validate_status


TEST = '''
from hashlib import sha256
import json
from pathlib import Path
import sys

root = Path('/tmp/work/src/flask')
sys.path.insert(0, str(root.parent))
import flask
import pytest

origin = Path(flask.__file__).resolve()
if origin != root/'__init__.py' or not Path(pytest.__file__).resolve().is_relative_to(Path(sys.prefix)):
    raise ValueError('Flask or pytest import origin changed')
Path('/tmp/origin.json').write_text(json.dumps({'path': str(origin), 'sha256': sha256(origin.read_bytes()).hexdigest(),
                                              'pytest_version': pytest.__version__}))
outcome = pytest.main(['-p', 'no:cacheprovider', '-rA', 'tests/test_cli.py'])
for name, module in list(sys.modules.items()):
    if name == 'flask' or name.startswith('flask.'):
        location = getattr(module, '__file__', None)
        if location and not Path(location).resolve().is_relative_to(root):
            raise ValueError('Loaded Flask module left the candidate package')
sys.exit(outcome)
'''


def execute():
    signal.alarm(108)
    if (sys.argv[1:] or {path.name for path in TRUSTED.iterdir()} != {
            'guest.py', 'fixed_runtime.py', 'shim.py', 'candidate.json', 'config.json', 'test.patch'}
            or not validate_status(Path('/proc/self/status').read_text())):
        raise ValueError('Flask guest entry mismatch')
    config = json.loads((TRUSTED / 'config.json').read_bytes())
    for name, expected in config['support_sha256'].items():
        if name not in ('guest.py', 'fixed_runtime.py') or digest((TRUSTED / name).read_bytes()) != expected:
            raise ValueError('Flask guest support changed')
    resource.setrlimit(resource.RLIMIT_FSIZE, (LIMIT, LIMIT))
    os.umask(0o077)
    sys.path.append(str(Path(sys.prefix) / 'lib/python3.11/site-packages'))
    installed = {name: importlib.metadata.version(name) for name in DEPENDENCIES}
    if installed != DEPENDENCIES or sys.version_info[:2] != (3, 11) or tree(Path('/testbed')) != config['image_tree_sha256']:
        raise ValueError('Flask image source or dependencies changed')
    delta = (TRUSTED / 'candidate.json').read_bytes()
    if (digest(delta) != config['delta_sha256']
            or digest((TRUSTED / 'test.patch').read_bytes()) != config['test_patch_sha256']):
        raise ValueError('Flask guest material changed')
    shutil.copytree('/testbed', WORK, ignore=shutil.ignore_patterns('.git', '__pycache__', '*.pyc', '*.pyo'))
    edits = apply_delta(json.loads(delta))
    os.environ.update(PYTHONHASHSEED='0', PYTHONIOENCODING='utf-8', PYTEST_DISABLE_PLUGIN_AUTOLOAD='1',
                      GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_SYSTEM='/dev/null')
    if run(['git', 'apply', '/trusted/test.patch'], 'test-apply', 12):
        raise ValueError('Fixed Flask test patch did not apply')
    before = tree(WORK)
    exit_code = run([sys.executable, '-I', '-B', '-c', TEST], 'native', 82)
    children = [path.name for path in Path('/proc').iterdir() if path.name.isdigit() and int(path.name) != os.getpid()]
    return {'phase': 'completed', 'candidate_sha256': config['candidate_sha256'],
            'environment_sha256': config['environment_sha256'], 'exit_code': exit_code,
            'candidate_import_verified': True, 'cleanup_children': not children, 'source_unchanged': before == tree(WORK),
            'origin': json.loads(Path('/tmp/origin.json').read_bytes()), 'dependencies': installed, 'edits': edits,
            'native_log': Path('/tmp/native.stdout').read_text(encoding='utf-8'),
            'native_stderr': Path('/tmp/native.stderr').read_text(encoding='utf-8')}


if __name__ == '__main__':
    try:
        result = execute()
    except Exception as error:
        result = {'phase': 'error', 'error_type': type(error).__name__, 'error_message': str(error)[:160]}
    print(json.dumps(result))
