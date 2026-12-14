"""Bind Flask 5063 to an existing-file candidate and trusted test material."""
import base64
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
import json
from pathlib import Path
import re

from agent.evaluation.native_source_view import check_deadline
from agent.evaluation.native_task_spec import NativeTaskSpec
from agent.evaluation.repository_candidate import CandidatePolicy, RepositoryCandidateSnapshot, freeze_candidate
from agent.evaluation.repository_observer import capture_tree, tree_fingerprint


TASK = 'pallets__flask-5063'
IMAGE = 'swebench/sweb.eval.x86_64.pallets_1776_flask-5063@sha256:e661f7a19d411a7b0c26e493fafbe145e3726672faec51ce7accfa269e99a164'
MODEL_TREE_SHA256 = '0760b6c7bd6980ed1969e9d63c3ea5624769d12b3fe95b488f298296666e274b'
IMAGE_TREE_SHA256 = '7f9e8624c1bcb7f708421d92ada9b9d3dd3e5c9af34dbbe9fa1268dbd8f14564'
SPEC_SHA256 = '20f0bd555b90a4a7e1f539bedca6860da5e0aa2d6cd8ddbf6405d25e80eeb0fb'
TEST_PATCH_SHA256 = 'e5b1124e11d391cc01f7d9d03ada6ccd629a817a3334d5980884ed276237bf96'
POLICY = CandidatePolicy(editable_prefixes=('src/flask',), protected_paths=('.git', 'tests'))
CASE_PREFIX = 'tests/test_cli.py::test_locate_app[cliapp.factory-'
CASE_MEMBERS = {
    CASE_PREFIX: (CASE_PREFIX + ' create_app () -app]',),
    CASE_PREFIX + 'create_app2("foo",': (
        CASE_PREFIX + 'create_app2("foo", "bar")-app2_foo_bar]',
        CASE_PREFIX + 'create_app2("foo", "bar", )-app2_foo_bar]',
    ),
}


def _encoded(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(',', ':')).encode()


def _sha(value: bytes) -> str:
    return sha256(value).hexdigest()


def member_spec(task: NativeTaskSpec) -> NativeTaskSpec:
    """Use all 57 physical case IDs of the exact frozen evaluator row."""
    if type(task) is not NativeTaskSpec or _sha(_encoded(asdict(task))) != SPEC_SHA256:
        raise ValueError('Fixed Flask 5063 task spec required')
    members = tuple(member for case in task.pass_to_pass for member in CASE_MEMBERS.get(case, (case,)))
    if len(members) != 55 or len(set((*members, *task.fail_to_pass))) != 57:
        raise ValueError('Fixed Flask 5063 case mapping changed')
    return replace(task, pass_to_pass=members)


@dataclass(frozen=True, slots=True)
class PreparedFlask5063Candidate:
    directory: Path
    baseline_root: Path
    task: NativeTaskSpec
    candidate_sha256: str
    environment_sha256: str
    inputs_sha256: str

    @property
    def inputs(self) -> Path:
        return self.directory / 'inputs'


def _ordinary(path: Path) -> Path:
    root = Path(path).absolute()
    if any(part.is_symlink() or part.is_junction() for part in (root, *root.parents)):
        raise ValueError('Linked Flask 5063 material path')
    return root.resolve()


def _support():
    here = Path(__file__).parent
    return {'guest.py': (here / 'guest.py').read_bytes(), 'fixed_runtime.py': (here / 'runtime.py').read_bytes()}


def _environment(support) -> str:
    identity = {'image': IMAGE, 'image_tree': IMAGE_TREE_SHA256, 'model_tree': MODEL_TREE_SHA256,
                'spec': SPEC_SHA256, 'patch': TEST_PATCH_SHA256, 'policy': asdict(POLICY),
                'adapter_sha256': _sha(Path(__file__).read_bytes()),
                'support_sha256': {name: _sha(body) for name, body in support.items()}}
    return _sha(_encoded(identity))


def _delta(baseline, sealed, deadline):
    old, before = capture_tree(baseline)
    check_deadline(deadline)
    files, manifest = capture_tree(sealed)
    check_deadline(deadline)
    directories = lambda data: [row for row in json.loads(data) if len(row) == 2]
    if _sha(before) != MODEL_TREE_SHA256 or files.keys() != old.keys() or directories(before) != directories(manifest):
        raise ValueError('Fixed Flask 5063 source layout required')
    edits, changed_bytes = [], 0
    for path in sorted(files):
        check_deadline(deadline)
        if old[path] == files[path]:
            continue
        parts = path.casefold().split('/')
        leaf = parts[-1]
        if (re.fullmatch(r'src/flask/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+\.py', path) is None
                or any(part in ('tests', 'testing', '__pycache__') for part in parts)
                or leaf == 'conftest.py' or leaf.startswith('test_') or leaf.endswith('_test.py')):
            raise ValueError('Flask 5063 requires edits to existing package Python source')
        changed_bytes += len(old[path]) + len(files[path])
        if len(edits) >= 64 or changed_bytes > POLICY.max_changed_bytes:
            raise ValueError('Flask 5063 candidate edit limit')
        edits.append({'path': path, 'before': _sha(old[path]), 'after': _sha(files[path]),
                      'content': base64.b64encode(files[path]).decode('ascii')})
    return _encoded(edits), _sha(manifest)


def _config(candidate_sha, delta, environment, support):
    return _encoded({'candidate_sha256': candidate_sha, 'delta_sha256': _sha(delta),
                     'environment_sha256': environment, 'image_tree_sha256': IMAGE_TREE_SHA256,
                     'test_patch_sha256': TEST_PATCH_SHA256,
                     'support_sha256': {name: _sha(body) for name, body in support.items()}})


def prepare_candidate(snapshot, *, baseline_root, task, test_patch, directory, execution_deadline):
    """Reseal an existing-file snapshot and export only its verified edits."""
    check_deadline(execution_deadline)
    member_spec(task)
    if type(test_patch) is not bytes or _sha(test_patch) != TEST_PATCH_SHA256:
        raise ValueError('Fixed Flask 5063 test patch required')
    if type(snapshot) is not RepositoryCandidateSnapshot:
        raise ValueError('Public Flask 5063 candidate snapshot required')
    baseline, source, directory = map(_ordinary, (baseline_root, snapshot.root, directory))
    if (directory.exists() or any(directory == root or directory in root.parents or root in directory.parents
                                  for root in (source, baseline))):
        raise ValueError('Fresh disjoint Flask 5063 preparation required')
    if tree_fingerprint(baseline) != MODEL_TREE_SHA256:
        raise ValueError('Fixed Flask 5063 model baseline required')
    check_deadline(execution_deadline)
    directory.mkdir()
    sealed = freeze_candidate(baseline, source, POLICY, directory / 'sealed')
    check_deadline(execution_deadline)
    if not sealed.ok or replace(sealed.snapshot, root=snapshot.root) != snapshot:
        raise ValueError('Flask 5063 snapshot failed its independent seal')
    delta, candidate_sha = _delta(baseline, sealed.snapshot.root, execution_deadline)
    if candidate_sha != snapshot.tree_sha256:
        raise ValueError('Flask 5063 candidate closure changed')
    support = _support()
    environment = _environment(support)
    config = _config(candidate_sha, delta, environment, support)
    inputs = directory / 'inputs'
    inputs.mkdir()
    for name, data in {'candidate.json': delta, 'config.json': config, 'test.patch': test_patch, **support}.items():
        check_deadline(execution_deadline)
        with (inputs / name).open('xb') as stream:
            stream.write(data)
    prepared = PreparedFlask5063Candidate(directory, baseline, task, snapshot.tree_sha256,
                                         environment, tree_fingerprint(inputs))
    validate_candidate_inputs(prepared, execution_deadline=execution_deadline)
    return prepared


def validate_candidate_inputs(prepared, *, execution_deadline):
    """Reject drift before a consumer uses an existing prepared candidate."""
    check_deadline(execution_deadline)
    if type(prepared) is not PreparedFlask5063Candidate:
        raise ValueError('Public Flask 5063 preparation required')
    member_spec(prepared.task)
    data, manifest = capture_tree(prepared.inputs)
    delta, candidate_sha = _delta(prepared.baseline_root, prepared.directory / 'sealed', execution_deadline)
    support = _support()
    environment = _environment(support)
    if (_sha(manifest) != prepared.inputs_sha256 or prepared.candidate_sha256 != candidate_sha
            or prepared.environment_sha256 != environment or len(json.loads(manifest)) != 5
            or any(data.get(name) != body for name, body in support.items())
            or data.get('candidate.json') != delta
            or data.get('config.json') != _config(candidate_sha, delta, environment, support)
            or _sha(data.get('test.patch', b'')) != TEST_PATCH_SHA256):
        raise ValueError('Flask 5063 material changed')
    check_deadline(execution_deadline)
