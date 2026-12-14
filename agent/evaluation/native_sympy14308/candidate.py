"""Prepare the immutable SymPy 14308 archive, wheel and candidate delta."""
import base64
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from pathlib import Path

from agent.evaluation.native_source_view import check_deadline
from agent.evaluation.native_sympy14308_materials import (
    ARCHIVE_SHA256, MODEL_TREE_SHA256, RUNTIME_IMAGE, TASK_SPEC_SHA256, TEST_PATCH_SHA256, WHEEL_SHA256, Sympy14308Materials,
)
from agent.evaluation.native_task_spec import NativeTaskSpec
from agent.evaluation.repository_candidate import RepositoryCandidateSnapshot
from agent.evaluation.repository_observer import capture_tree, tree_fingerprint

from .runtime import ARGV, WHEEL_NAME, valid_edit_path


@dataclass(frozen=True, slots=True)
class PreparedSympy14308Candidate:
    directory: Path
    task: NativeTaskSpec
    candidate_sha256: str
    environment_sha256: str
    inputs_sha256: str

    @property
    def inputs(self):
        return self.directory / 'inputs'


def _sha(content):
    return sha256(content).hexdigest()


def _encode(content):
    return json.dumps(content, sort_keys=True, separators=(',', ':')).encode()


def _support():
    here = Path(__file__).parent
    return {'guest.py': (here / 'guest.py').read_bytes(), 'fixed_runtime.py': (here / 'runtime.py').read_bytes()}


def _environment(support):
    return _sha(_encode({'image': RUNTIME_IMAGE, 'baseline': MODEL_TREE_SHA256, 'test_patch': TEST_PATCH_SHA256,
        'archive': ARCHIVE_SHA256, 'wheel': WHEEL_SHA256, 'support': {name: _sha(body) for name, body in support.items()}}))


def prepare_candidate(snapshot, materials, *, baseline_root, directory, execution_deadline):
    check_deadline(execution_deadline)
    if type(snapshot) is not RepositoryCandidateSnapshot or type(materials) is not Sympy14308Materials:
        raise ValueError('Frozen SymPy candidate and materials required')
    if (materials.baseline_sha256 != MODEL_TREE_SHA256 or materials.runtime_image != RUNTIME_IMAGE
            or _sha(materials.archive) != ARCHIVE_SHA256 or _sha(materials.wheel) != WHEEL_SHA256
            or _sha(materials.test_patch) != TEST_PATCH_SHA256):
        raise ValueError('Fixed SymPy execution material changed')
    directory = Path(directory).absolute()
    baseline = Path(baseline_root).resolve(strict=True)
    source_root = snapshot.root.resolve(strict=True)
    if (any(path.is_symlink() or path.is_junction() for path in (directory, *directory.parents))
            or any(directory == root or root in directory.parents or directory in root.parents for root in (baseline, source_root))):
        raise ValueError('Disjoint SymPy candidate preparation required')
    original, origin_manifest = capture_tree(baseline_root)
    changed, snapshot_manifest = capture_tree(snapshot.root)
    if (_sha(origin_manifest) != MODEL_TREE_SHA256 or _sha(snapshot_manifest) != snapshot.tree_sha256
            or snapshot_manifest != snapshot.manifest_bytes or original.keys() != changed.keys()
            or [row for row in json.loads(origin_manifest) if len(row)==2]
            != [row for row in json.loads(snapshot_manifest) if len(row)==2]):
        raise ValueError('Fixed SymPy candidate closure changed')
    edits, changed_bytes = [], 0
    for name in sorted(original):
        check_deadline(execution_deadline)
        before, after = original[name], changed[name]
        if before == after:
            continue
        changed_bytes += len(before)+len(after)
        if not valid_edit_path(name) or changed_bytes > 256 * 1024 or len(edits) >= 64:
            raise ValueError('SymPy candidate must edit existing package Python files within its byte budget')
        edits.append({'path': name, 'before': _sha(before), 'after': _sha(after),
                      'content': base64.b64encode(after).decode()})
    if [(item['path'], item['before'], item['after']) for item in edits] != [
            (change.path, change.before_sha256, change.after_sha256) for change in snapshot.changes]:
        raise ValueError('SymPy candidate delta differs from its seal')
    directory.mkdir()
    inputs = directory / 'inputs'
    inputs.mkdir()
    support = _support()
    environment = _environment(support)
    delta = _encode(edits)
    config = _encode({'argv': materials.task.test_argv, 'environment_sha256': environment,
                      'candidate_sha256': snapshot.tree_sha256, 'delta_sha256': _sha(delta),
                      'origin_sha256': _sha(changed['sympy/__init__.py'])})
    for name, data in {'source.tar': materials.archive, WHEEL_NAME: materials.wheel, 'test.patch': materials.test_patch,
                       'candidate.json': delta, 'config.json': config, **support}.items():
        check_deadline(execution_deadline)
        with (inputs/name).open('xb') as stream:
            stream.write(data)
    prepared = PreparedSympy14308Candidate(directory, materials.task, snapshot.tree_sha256, environment, tree_fingerprint(inputs))
    validate_candidate_inputs(prepared, execution_deadline=execution_deadline)
    return prepared


def validate_candidate_inputs(prepared, *, execution_deadline):
    check_deadline(execution_deadline)
    if (type(prepared) is not PreparedSympy14308Candidate or type(prepared.task) is not NativeTaskSpec
            or _sha(_encode(asdict(prepared.task))) != TASK_SPEC_SHA256):
        raise ValueError('Fixed SymPy candidate preparation required')
    inputs, manifest = capture_tree(prepared.inputs)
    support = _support()
    expected = {'source.tar': ARCHIVE_SHA256, WHEEL_NAME: WHEEL_SHA256, 'test.patch': TEST_PATCH_SHA256,
                **{name: _sha(body) for name, body in support.items()}}
    if (_sha(manifest) != prepared.inputs_sha256 or set(inputs) != {*expected, 'config.json', 'candidate.json'}
            or len(json.loads(manifest)) != len(inputs) or prepared.environment_sha256 != _environment(support)
            or any(_sha(inputs[name]) != known for name, known in expected.items())):
        raise ValueError('Prepared SymPy candidate materials changed')
    config = json.loads(inputs['config.json'])
    if (set(config) != {'argv','candidate_sha256','environment_sha256','delta_sha256','origin_sha256'}
            or tuple(config['argv']) != ARGV or config['candidate_sha256'] != prepared.candidate_sha256
            or config['environment_sha256'] != prepared.environment_sha256
            or config['delta_sha256'] != _sha(inputs['candidate.json'])):
        raise ValueError('Prepared SymPy candidate config changed')
    check_deadline(execution_deadline)
