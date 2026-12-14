"""Fixed inputs for the locally calibrated SymPy 14308 legacy runtime."""
from dataclasses import asdict, dataclass, field
from hashlib import sha256
import json
from pathlib import Path

from agent.evaluation.native_source_view import check_deadline
from agent.evaluation.native_task_spec import NativeTaskSpec
from agent.evaluation.repository_observer import tree_fingerprint
from agent.workspace import has_single_regular_file_link


RUNTIME_IMAGE = ('swebench/sweb.eval.x86_64.scikit-learn_1776_scikit-learn-13496'
                 '@sha256:50a7f61f8c04f76a665865e6431306d64e741a9447fb9ee23edfac0fad72e00a')
PYTHON_VERSION = '3.6.13'
TASK_SPEC_SHA256 = 'edf94d9c04b3d91416b735b169ad21eb212d5ed971cf74629015a785da62d5e3'
MODEL_TREE_SHA256 = '403c74fef0855e9009a974e91ba3ed526112c6578a9e1dc32028e896a93a8294'
TEST_PATCH_SHA256 = '3df30a37bf95d292040bc0ade3b9502a3ca8215b275af1aee82e1f786a4c62e2'
ARCHIVE_SHA256 = '7bfaa4da3f78d334db75bfbd4d8d373e767be729fe53af3bdba0b6c05bc88615'
WHEEL_SHA256 = 'a0b2b9fe80bbcd81a6647ff13108738cfb482d481d826cc0e02f5b35e5c88d2c'


@dataclass(frozen=True, slots=True)
class Sympy14308Materials:
    runtime_image: str
    python_version: str
    task: NativeTaskSpec
    baseline_sha256: str
    archive: bytes = field(repr=False)
    wheel: bytes = field(repr=False)
    test_patch: bytes = field(repr=False)


def _read_pinned(path, *, size, digest, kind, deadline):
    check_deadline(deadline)
    path = Path(path).absolute()
    if (any(member.is_symlink() or member.is_junction() for member in (path, *path.parents))
            or not has_single_regular_file_link(path) or path.stat().st_size != size):
        raise ValueError(f'Fixed SymPy 14308 {kind} required')
    with path.open('rb') as stream:
        data = stream.read(size+1)
    if len(data) != size or sha256(data).hexdigest() != digest:
        raise ValueError(f'Fixed SymPy 14308 {kind} changed')
    check_deadline(deadline)
    return data


def freeze_materials(*, task, baseline_root, source_archive, wheel, test_patch, execution_deadline):
    """Freeze independently pinned bytes for a later isolated legacy runner."""
    check_deadline(execution_deadline)
    if type(task) is not NativeTaskSpec:
        raise ValueError('Fixed SymPy 14308 task spec required')
    task_bytes = json.dumps(asdict(task), sort_keys=True, separators=(',', ':')).encode()
    if sha256(task_bytes).hexdigest() != TASK_SPEC_SHA256:
        raise ValueError('Fixed SymPy 14308 task spec changed')
    if type(test_patch) is not bytes or sha256(test_patch).hexdigest() != TEST_PATCH_SHA256:
        raise ValueError('Fixed SymPy 14308 test patch required')
    archive = _read_pinned(source_archive, size=28_190_720, digest=ARCHIVE_SHA256,
                           kind='source archive', deadline=execution_deadline)
    wheel_data = _read_pinned(wheel, size=536_198, digest=WHEEL_SHA256, kind='mpmath wheel', deadline=execution_deadline)
    actual_baseline = tree_fingerprint(baseline_root)
    check_deadline(execution_deadline)
    if actual_baseline != MODEL_TREE_SHA256:
        raise ValueError('Fixed SymPy 14308 model baseline required')
    return Sympy14308Materials(RUNTIME_IMAGE, PYTHON_VERSION, task, actual_baseline, archive, wheel_data, test_patch)
