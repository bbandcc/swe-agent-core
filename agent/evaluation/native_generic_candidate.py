"""Shared declarative candidate preparation, runtime status check, and guest validation.

Used exclusively by closed reviewed NoTLS profiles registered in
`REVIEWED_RUNNER_PROFILES`. Never accepts arbitrary repositories or unreviewed
profiles, and never bypasses downstream phase-aware baseline/post grading.
"""
import base64
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
import json
from pathlib import Path
import re

from agent.evaluation.native_django_baseline import (
    DJANGO15252_TASK_ID,
    project_django15252_baseline_log,
)
from agent.evaluation.native_generic_runner import (
    NoTlsRunnerProfile,
    REVIEWED_RUNNER_PROFILES,
    canonical_runner_profile,
)
from agent.evaluation.native_result import NativeCaseRejection
from agent.evaluation.native_log import MAX_LOG_BYTES, parse_native_log
from agent.evaluation.native_source_view import check_deadline
from agent.evaluation.native_task_spec import NativeTaskSpec
from agent.evaluation.repository_candidate import RepositoryCandidateSnapshot, freeze_candidate
from agent.evaluation.repository_observer import capture_tree, tree_fingerprint
from agent.workspace import has_single_regular_file_link


_RESERVED_INPUT_NAMES = frozenset({'candidate.json', 'config.json', 'test.patch', 'shim.py'})
_SAFE_SUPPORT_NAME = re.compile(r'[A-Za-z0-9_.-]{1,128}')
_WINDOWS_RESERVED_NAME = re.compile(r'(?i:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?')


def _encoded(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(',', ':')).encode()


def _sha(data: bytes) -> str:
    return sha256(data).hexdigest()


def _ordinary(path: Path) -> Path:
    root = Path(path).absolute()
    if any(part.is_symlink() or part.is_junction() for part in (root, *root.parents)):
        raise ValueError('Linked generic native material path')
    return root.resolve()


@dataclass(frozen=True, slots=True)
class PreparedGenericCandidate:
    profile_key: str
    directory: Path
    baseline_root: Path
    task: NativeTaskSpec
    candidate_sha256: str
    environment_sha256: str
    inputs_sha256: str
    expected_model_tree_sha256: str
    expected_test_patch_sha256: str
    package_prefix: str
    support_sha256: tuple[tuple[str, str], ...] = ()

    @property
    def inputs(self) -> Path:
        return self.directory / 'inputs'


def validate_status(text: str) -> bool:
    """Verify container /proc/1/status runs as nobody (65534) with zero caps."""
    if type(text) is not str:
        return False
    try:
        facts = dict(line.split(':', 1) for line in text.splitlines() if ':' in line)
        return (
            all(facts[key].split() == ['65534'] * 4 for key in ('Uid', 'Gid'))
            and facts['Groups'].split() in ([], ['65534'])
            and facts['NoNewPrivs'].strip() == '1'
            and all(int(facts['Cap' + name], 16) == 0 for name in ('Inh', 'Prm', 'Eff', 'Bnd', 'Amb'))
        )
    except (KeyError, ValueError):
        return False


def _validate_support_name(name: object, seen_folded: set[str]) -> str:
    if (type(name) is not str
            or not _SAFE_SUPPORT_NAME.fullmatch(name)
            or name in ('.', '..')
            or name.endswith('.')
            or _WINDOWS_RESERVED_NAME.fullmatch(name) is not None):
        raise ValueError('Invalid generic support file entry')
    folded = name.casefold()
    if folded in _RESERVED_INPUT_NAMES or folded in seen_folded:
        raise ValueError('Invalid generic support file entry')
    seen_folded.add(folded)
    return name


def _validate_support_files(support_files: dict[str, bytes] | None) -> dict[str, bytes]:
    if support_files is None:
        return {}
    if type(support_files) is not dict or len(support_files) > 32:
        raise ValueError('Bounded generic support files required')
    validated: dict[str, bytes] = {}
    seen_folded: set[str] = set()
    for name, body in support_files.items():
        valid_name = _validate_support_name(name, seen_folded)
        if type(body) is not bytes or len(body) > 32 * 1024 * 1024:
            raise ValueError('Invalid generic support file entry')
        validated[valid_name] = body
    return validated


def _validate_support_hashes(support_sha256: object) -> dict[str, str]:
    if type(support_sha256) is not tuple or len(support_sha256) > 32:
        raise ValueError('Invalid generic support file hashes')
    hashes: dict[str, str] = {}
    seen_folded: set[str] = set()
    for item in support_sha256:
        if type(item) is not tuple or len(item) != 2:
            raise ValueError('Invalid generic support file hashes')
        name, digest = item
        valid_name = _validate_support_name(name, seen_folded)
        if type(digest) is not str or not re.fullmatch(r'[a-f0-9]{64}', digest):
            raise ValueError('Invalid generic support file hashes')
        hashes[valid_name] = digest
    return hashes


def _delta(
    baseline: Path,
    sealed: Path,
    *,
    expected_model_tree_sha256: str,
    package_prefix: str,
    max_changed_bytes: int,
    max_entries: int,
    deadline: float,
) -> tuple[bytes, str]:
    old, before = capture_tree(baseline, max_entries=max_entries)
    check_deadline(deadline)
    files, manifest = capture_tree(sealed, max_entries=max_entries)
    check_deadline(deadline)
    directories = lambda data: [row for row in json.loads(data) if len(row) == 2]
    if (_sha(before) != expected_model_tree_sha256
            or files.keys() != old.keys()
            or directories(before) != directories(manifest)):
        raise ValueError('Fixed generic source layout required')
    pattern = re.compile(re.escape(package_prefix) + r'/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+\.py')
    edits, changed_bytes = [], 0
    for path in sorted(files):
        check_deadline(deadline)
        if old[path] == files[path]:
            continue
        parts = path.casefold().split('/')
        leaf = parts[-1]
        if (pattern.fullmatch(path) is None
                or any(part in ('tests', 'testing', '__pycache__') for part in parts)
                or leaf == 'conftest.py' or leaf.startswith('test_') or leaf.endswith('_test.py')):
            raise ValueError('Generic profile requires edits to existing package Python source')
        changed_bytes += len(old[path]) + len(files[path])
        if len(edits) >= 64 or changed_bytes > max_changed_bytes:
            raise ValueError('Generic candidate edit limit exceeded')
        edits.append({
            'path': path,
            'before': _sha(old[path]),
            'after': _sha(files[path]),
            'content': base64.b64encode(files[path]).decode('ascii'),
        })
    return _encoded(edits), _sha(manifest)


def _environment(
    profile: NoTlsRunnerProfile,
    task: NativeTaskSpec,
    expected_model_tree_sha256: str,
    support_hashes: dict[str, str],
) -> str:
    identity = {
        'profile': profile.pins.key,
        'image': profile.pins.image,
        'task_id': task.instance_id,
        'row_sha256': task.row_sha256,
        'spec_sha256': _sha(_encoded(asdict(task))),
        'model_tree_sha256': expected_model_tree_sha256,
        'test_patch_sha256': task.test_patch_sha256,
        'policy': asdict(profile.candidate_policy),
        'adapter_sha256': _sha(Path(__file__).read_bytes()),
        'support_sha256': support_hashes,
    }
    return _sha(_encoded(identity))


def _config(
    profile: NoTlsRunnerProfile,
    task: NativeTaskSpec,
    candidate_sha: str,
    delta: bytes,
    environment: str,
    support_hashes: dict[str, str],
) -> bytes:
    return _encoded({
        'profile': profile.pins.key,
        'task_id': task.instance_id,
        'base_commit': task.base_commit,
        'candidate_sha256': candidate_sha,
        'delta_sha256': _sha(delta),
        'environment_sha256': environment,
        'test_patch_sha256': task.test_patch_sha256,
        'support_sha256': support_hashes,
    })


def prepare_generic_candidate(
    profile: NoTlsRunnerProfile,
    snapshot: RepositoryCandidateSnapshot,
    *,
    baseline_root: Path,
    task: NativeTaskSpec,
    test_patch: bytes,
    directory: Path,
    execution_deadline: float,
    expected_model_tree_sha256: str,
    support_files: dict[str, bytes] | None = None,
) -> PreparedGenericCandidate:
    """Independently reseal a candidate snapshot and emit verified container inputs."""
    check_deadline(execution_deadline)
    profile = canonical_runner_profile(profile)
    if (type(task) is not NativeTaskSpec
            or task.instance_id != profile.pins.task_id
            or (profile.expected_row_sha256 is not None and task.row_sha256 != profile.expected_row_sha256)):
        raise ValueError(f'Fixed {profile.display_name} task spec required')
    if type(test_patch) is not bytes or _sha(test_patch) != task.test_patch_sha256:
        raise ValueError(f'Fixed {profile.display_name} test patch required')
    if type(snapshot) is not RepositoryCandidateSnapshot:
        raise ValueError(f'Public {profile.display_name} candidate snapshot required')
    if (type(expected_model_tree_sha256) is not str
            or not re.fullmatch(r'[a-f0-9]{64}', expected_model_tree_sha256)):
        raise ValueError('Pinned baseline tree sha256 required')
    if len(profile.candidate_policy.editable_prefixes) != 1:
        raise ValueError('Single reviewed package prefix required')
    package_prefix = profile.candidate_policy.editable_prefixes[0]
    validated_support = _validate_support_files(support_files)
    baseline, source, directory = map(_ordinary, (baseline_root, snapshot.root, directory))
    if (directory.exists()
            or any(directory == root or directory in root.parents or root in directory.parents
                   for root in (source, baseline))):
        raise ValueError(f'Fresh disjoint {profile.display_name} preparation required')
    if tree_fingerprint(baseline, max_entries=profile.candidate_policy.max_entries) != expected_model_tree_sha256:
        raise ValueError(f'Fixed {profile.display_name} model baseline required')
    check_deadline(execution_deadline)
    directory.mkdir()
    sealed = freeze_candidate(baseline, source, profile.candidate_policy, directory / 'sealed')
    check_deadline(execution_deadline)
    if not sealed.ok or replace(sealed.snapshot, root=snapshot.root) != snapshot:
        raise ValueError(f'{profile.display_name} snapshot failed its independent seal')
    delta, candidate_sha = _delta(
        baseline,
        sealed.snapshot.root,
        expected_model_tree_sha256=expected_model_tree_sha256,
        package_prefix=package_prefix,
        max_changed_bytes=profile.candidate_policy.max_changed_bytes,
        max_entries=profile.candidate_policy.max_entries,
        deadline=execution_deadline,
    )
    if candidate_sha != snapshot.tree_sha256:
        raise ValueError(f'{profile.display_name} candidate closure changed')
    support_hashes = {name: _sha(body) for name, body in sorted(validated_support.items())}
    environment = _environment(profile, task, expected_model_tree_sha256, support_hashes)
    config = _config(profile, task, candidate_sha, delta, environment, support_hashes)
    inputs = directory / 'inputs'
    inputs.mkdir()
    payload = {'candidate.json': delta, 'config.json': config, 'test.patch': test_patch, **validated_support}
    for name, body in payload.items():
        check_deadline(execution_deadline)
        with (inputs / name).open('xb') as stream:
            stream.write(body)
    prepared = PreparedGenericCandidate(
        profile_key=profile.pins.key,
        directory=directory,
        baseline_root=baseline,
        task=task,
        candidate_sha256=snapshot.tree_sha256,
        environment_sha256=environment,
        inputs_sha256=tree_fingerprint(inputs),
        expected_model_tree_sha256=expected_model_tree_sha256,
        expected_test_patch_sha256=task.test_patch_sha256,
        package_prefix=package_prefix,
        support_sha256=tuple(sorted(support_hashes.items())),
    )
    validate_candidate_inputs(prepared, execution_deadline=execution_deadline)
    return prepared


def validate_candidate_inputs(prepared: PreparedGenericCandidate, *, execution_deadline: float) -> None:
    """Reject any input drift before container execution."""
    check_deadline(execution_deadline)
    if type(prepared) is not PreparedGenericCandidate:
        raise ValueError('Public generic preparation required')
    profile = REVIEWED_RUNNER_PROFILES.get(prepared.profile_key)
    if profile is None:
        raise ValueError('Reviewed generic profile required')
    profile = canonical_runner_profile(profile)
    if (type(prepared.task) is not NativeTaskSpec
            or prepared.task.instance_id != profile.pins.task_id
            or (profile.expected_row_sha256 is not None and prepared.task.row_sha256 != profile.expected_row_sha256)
            or len(profile.candidate_policy.editable_prefixes) != 1
            or prepared.package_prefix != profile.candidate_policy.editable_prefixes[0]
            or prepared.expected_test_patch_sha256 != prepared.task.test_patch_sha256):
        raise ValueError('Generic prepared task mismatch')
    support_hashes = _validate_support_hashes(prepared.support_sha256)
    data, manifest = capture_tree(prepared.inputs)
    delta, candidate_sha = _delta(
        prepared.baseline_root,
        prepared.directory / 'sealed',
        expected_model_tree_sha256=prepared.expected_model_tree_sha256,
        package_prefix=prepared.package_prefix,
        max_changed_bytes=profile.candidate_policy.max_changed_bytes,
        max_entries=profile.candidate_policy.max_entries,
        deadline=execution_deadline,
    )
    environment = _environment(profile, prepared.task, prepared.expected_model_tree_sha256, support_hashes)
    expected_config = _config(profile, prepared.task, candidate_sha, delta, environment, support_hashes)
    expected_names = {'candidate.json', 'config.json', 'test.patch', *support_hashes.keys()}
    if (_sha(manifest) != prepared.inputs_sha256
            or prepared.candidate_sha256 != candidate_sha
            or prepared.environment_sha256 != environment
            or len(json.loads(manifest)) != len(expected_names)
            or set(data) != expected_names
            or data.get('candidate.json') != delta
            or data.get('config.json') != expected_config
            or _sha(data.get('test.patch', b'')) != prepared.expected_test_patch_sha256
            or any(_sha(data[name]) != digest for name, digest in support_hashes.items())):
        raise ValueError(f'{profile.display_name} material changed')
    check_deadline(execution_deadline)


def validate_guest(prepared: PreparedGenericCandidate, result: dict, *, execution_deadline: float) -> None:
    """Validate bounded guest report structure, edit hashes, and case roster."""
    check_deadline(execution_deadline)
    if type(prepared) is not PreparedGenericCandidate or type(result) is not dict:
        raise ValueError('Incomplete generic native result')
    profile = canonical_runner_profile(REVIEWED_RUNNER_PROFILES.get(prepared.profile_key))
    spec = prepared.task
    if (type(spec) is not NativeTaskSpec
            or spec.instance_id != profile.pins.task_id
            or (profile.expected_row_sha256 is not None and spec.row_sha256 != profile.expected_row_sha256)):
        raise ValueError(f'Fixed {profile.display_name} task spec required')
    cases = spec.fail_to_pass + spec.pass_to_pass
    log = result.get('native_log')
    exit_code = result.get('exit_code')
    try:
        log_ok = type(log) is str and len(log) <= MAX_LOG_BYTES and len(log.encode('utf-8')) <= MAX_LOG_BYTES
    except UnicodeEncodeError:
        log_ok = False
    if (not log_ok
            or type(exit_code) is not int
            or exit_code not in (0, 1)
            or result.get('native_stderr') != ''):
        raise ValueError(f'Incomplete {profile.display_name} native result')
    candidate_path = _ordinary(prepared.inputs / 'candidate.json')
    if not has_single_regular_file_link(candidate_path):
        raise ValueError(f'{profile.display_name} candidate edits unavailable')
    expected_edits = json.loads(candidate_path.read_bytes())
    if result.get('edits') != {edit['path']: edit['after'] for edit in expected_edits}:
        raise ValueError(f'{profile.display_name} candidate edits mismatch')
    policy = profile.baseline_error_policy
    parse_input = log
    allowed_errors: frozenset[str] = frozenset()
    if policy is not None and exit_code == 1:
        if (policy.task_id != spec.instance_id
                or policy.row_sha256 != spec.row_sha256
                or not set(policy.allowed_cases) <= set(spec.fail_to_pass)):
            raise ValueError(f'{profile.display_name} baseline error policy mismatch')
        if spec.instance_id == DJANGO15252_TASK_ID:
            try:
                parse_input, _ = project_django15252_baseline_log(spec, log)
                allowed_errors = frozenset(policy.allowed_cases)
            except ValueError:
                # Non-baseline failing post runs (e.g. partial fix or P2P regression)
                # stay unprojected with strict binary PASSED/FAILED checks only.
                parse_input = log
                allowed_errors = frozenset()
        else:
            allowed_errors = frozenset(policy.allowed_cases)
    parsed = parse_native_log(spec.parser_id, parse_input, cases)
    if (not parsed.complete
            or any(status not in (('PASSED', 'FAILED', 'ERROR') if case in allowed_errors else ('PASSED', 'FAILED'))
                   for case, status in parsed.cases)
            or exit_code != int(not parsed.strict_passed)):
        raise NativeCaseRejection(f'{profile.display_name} native case results are incomplete')
    check_deadline(execution_deadline)
