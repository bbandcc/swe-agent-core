"""Declarative closed-registry NoTLS runner state machine and terminal seal."""
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
import json
from pathlib import Path
import re
import time
from types import MappingProxyType
import uuid

from agent.evaluation import native_nontls_container, native_nontls_lease, native_xarray4094
from agent.evaluation.native_nontls_profile import (
    ASTROPY6938,
    ASTROPY14995,
    DJANGO13768,
    DJANGO15252,
    FLASK5063,
    MATPLOTLIB23913,
    MATPLOTLIB25079,
    PYLINT7228,
    SKLEARN13142,
    SKLEARN13496,
    SPHINX7975,
    SPHINX8435,
    SYMPY14308,
    SYMPY18835,
    XARRAY4094,
    _NoTlsPins,
    canonical_pins,
)
from agent.evaluation.native_observer import native_observer_spec, observe_native_result
from agent.evaluation.native_receipts import bind_native_receipts
from agent.evaluation.native_result import (
    NativeAttemptIdentity,
    NativeBaselineErrorPolicy,
    REVIEWED_BASELINE_ERROR_POLICIES,
)
from agent.evaluation.native_task_spec import NativeTaskSpec
from agent.evaluation.repository_candidate import CandidatePolicy, freeze_candidate
from agent.evaluation.repository_observer import capture_tree, tree_fingerprint
from agent.runtime import RunIdentity
from agent.verification.contracts import (
    VerificationAttempt,
    VerificationAttemptStatus,
    VerificationCheckStatus,
    VerificationResult,
    VerificationSummary,
    verification_spec_digest,
)


def _sha(data: bytes) -> str:
    return sha256(data).hexdigest()


_SAFE_ERROR_CODE = re.compile(r'^[a-z][a-z0-9_:=]{0,95}$')


def _safe_os_error_code(error: OSError) -> str:
    winerror = getattr(error, 'winerror', None)
    if type(winerror) is int and winerror > 0:
        return f'os_error:winerror={winerror}'
    err_no = getattr(error, 'errno', None)
    if type(err_no) is int and err_no > 0:
        return f'os_error:errno={err_no}'
    if isinstance(error, PermissionError):
        return 'os_error:permission_denied'
    if isinstance(error, FileExistsError):
        return 'os_error:file_exists'
    if isinstance(error, FileNotFoundError):
        return 'os_error:file_not_found'
    return 'os_error'


@dataclass(frozen=True, slots=True)
class NoTlsRunnerProfile:
    """Closed declarative profile for one reviewed NoTLS native task runner."""
    pins: _NoTlsPins
    check_seconds: int
    observer_reserve_seconds: int
    observer_timeout_seconds: int
    candidate_policy: CandidatePolicy
    display_name: str
    expected_row_sha256: str | None = None
    baseline_error_policy: NativeBaselineErrorPolicy | None = None


REVIEWED_RUNNER_PROFILES = MappingProxyType({
    'flask5063': NoTlsRunnerProfile(
        pins=FLASK5063,
        check_seconds=195,
        observer_reserve_seconds=25,
        observer_timeout_seconds=25,
        candidate_policy=CandidatePolicy(editable_prefixes=('src/flask',), protected_paths=('.git', 'tests')),
        display_name='Flask 5063',
    ),
    'sympy14308': NoTlsRunnerProfile(
        pins=SYMPY14308,
        check_seconds=300,
        observer_reserve_seconds=35,
        observer_timeout_seconds=30,
        candidate_policy=CandidatePolicy(editable_prefixes=('sympy',), protected_paths=('.git', 'tests')),
        display_name='SymPy 14308',
    ),
    'sklearn13496': NoTlsRunnerProfile(
        pins=SKLEARN13496,
        check_seconds=300,
        observer_reserve_seconds=30,
        observer_timeout_seconds=30,
        candidate_policy=CandidatePolicy(editable_prefixes=('sklearn',), protected_paths=('.git', 'tests')),
        display_name='Scikit-learn 13496',
        expected_row_sha256='fd4c2397c39cf175752714c0bd967813d7b3db8044b28cb9d345eac7f2f00238',
    ),
    'sklearn13142': NoTlsRunnerProfile(
        pins=SKLEARN13142,
        check_seconds=300,
        observer_reserve_seconds=30,
        observer_timeout_seconds=30,
        candidate_policy=CandidatePolicy(editable_prefixes=('sklearn',), protected_paths=('.git', 'tests')),
        display_name='Scikit-learn 13142',
        expected_row_sha256='721ebbb6919e1a52da60b499046fa31522b4ead7fbf81cab0d157afcb233a7b9',
    ),
    'xarray4094': NoTlsRunnerProfile(
        pins=XARRAY4094,
        check_seconds=300,
        observer_reserve_seconds=30,
        observer_timeout_seconds=30,
        candidate_policy=CandidatePolicy(
            editable_prefixes=('xarray',), protected_paths=('.git', 'tests'), max_changed_bytes=288 * 1024,
        ),
        display_name='Xarray 4094',
        expected_row_sha256='23c23d2be25e6bff0340f075df73105d953d56a5db7ec1017a8480e7f81053d1',
    ),
    'sphinx7975': NoTlsRunnerProfile(
        pins=SPHINX7975,
        check_seconds=300,
        observer_reserve_seconds=30,
        observer_timeout_seconds=30,
        candidate_policy=CandidatePolicy(editable_prefixes=('sphinx',), protected_paths=('.git', 'tests')),
        display_name='Sphinx 7975',
        expected_row_sha256='2d7c7ebdce69eb852145180ca781240537a93bb54d95c50cb293659b76d3a414',
    ),
    'sphinx8435': NoTlsRunnerProfile(
        pins=SPHINX8435,
        check_seconds=300,
        observer_reserve_seconds=30,
        observer_timeout_seconds=30,
        candidate_policy=CandidatePolicy(editable_prefixes=('sphinx',), protected_paths=('.git', 'tests')),
        display_name='Sphinx 8435',
        expected_row_sha256='f95e4e518d150e40f4ef61d7ad9ff3082be0bf852a8ee7039a0c502f6c287a60',
    ),
    'pylint7228': NoTlsRunnerProfile(
        pins=PYLINT7228,
        check_seconds=300,
        observer_reserve_seconds=30,
        observer_timeout_seconds=30,
        candidate_policy=CandidatePolicy(editable_prefixes=('pylint',), protected_paths=('.git', 'tests')),
        display_name='Pylint 7228',
        expected_row_sha256='9b2cc6be503f8573447ab9dc98c71598abeeeb81fb60cd80865f2bf7ea6ecade',
    ),
    'astropy6938': NoTlsRunnerProfile(
        pins=ASTROPY6938,
        check_seconds=300,
        observer_reserve_seconds=30,
        observer_timeout_seconds=30,
        candidate_policy=CandidatePolicy(editable_prefixes=('astropy',), protected_paths=('.git', 'tests')),
        display_name='Astropy 6938',
        expected_row_sha256='b59a585b1c64760e923ad106f7e1334f5f4d5ab8a8317c91ff4e55c2842ebd2b',
    ),
    'astropy14995': NoTlsRunnerProfile(
        pins=ASTROPY14995,
        check_seconds=300,
        observer_reserve_seconds=30,
        observer_timeout_seconds=30,
        candidate_policy=CandidatePolicy(editable_prefixes=('astropy',), protected_paths=('.git', 'tests')),
        display_name='Astropy 14995',
        expected_row_sha256='753d6ceea8e4e59b4380c0dff66e091f7991d71685b2ae3100b4963afd57b28a',
    ),
    'matplotlib23913': NoTlsRunnerProfile(
        pins=MATPLOTLIB23913,
        check_seconds=300,
        observer_reserve_seconds=30,
        observer_timeout_seconds=30,
        candidate_policy=CandidatePolicy(editable_prefixes=('lib/matplotlib',), protected_paths=('.git', 'tests')),
        display_name='Matplotlib 23913',
        expected_row_sha256='689374ed32c1df53f988f9fc176727e667e97b0501ec20519f1d924abab0cae6',
    ),
    'matplotlib25079': NoTlsRunnerProfile(
        pins=MATPLOTLIB25079,
        check_seconds=300,
        observer_reserve_seconds=30,
        observer_timeout_seconds=30,
        candidate_policy=CandidatePolicy(editable_prefixes=('lib/matplotlib',), protected_paths=('.git', 'tests')),
        display_name='Matplotlib 25079',
        expected_row_sha256='e80a7c4755a27f34e6bd32fdce3e0c853895eb2ac34464f9369a5ce06e91cac6',
    ),
    'django13768': NoTlsRunnerProfile(
        pins=DJANGO13768,
        check_seconds=600,
        observer_reserve_seconds=30,
        observer_timeout_seconds=30,
        candidate_policy=CandidatePolicy(editable_prefixes=('django',), protected_paths=('.git', 'tests'), max_entries=8192),
        display_name='Django 13768',
        expected_row_sha256='e0fa80b4956821ba00daf5143e86030d87d832e5f5560a9bdff2d2c3023d843d',
    ),
    'django15252': NoTlsRunnerProfile(
        pins=DJANGO15252,
        check_seconds=600,
        observer_reserve_seconds=30,
        observer_timeout_seconds=30,
        candidate_policy=CandidatePolicy(editable_prefixes=('django',), protected_paths=('.git', 'tests'), max_entries=8192),
        display_name='Django 15252',
        expected_row_sha256='200772f4872d27ebd870d676acd75648f0faefd612303823d5ba671d2c47e181',
        baseline_error_policy=REVIEWED_BASELINE_ERROR_POLICIES['django__django-15252'],
    ),
    'sympy18835': NoTlsRunnerProfile(
        pins=SYMPY18835,
        check_seconds=300,
        observer_reserve_seconds=30,
        observer_timeout_seconds=30,
        candidate_policy=CandidatePolicy(editable_prefixes=('sympy',), protected_paths=('.git', 'tests')),
        display_name='SymPy 18835',
        expected_row_sha256='4bedb1b968f8c1408e9dca0fa17963696b125777817a0135fd684dd885547816',
        baseline_error_policy=REVIEWED_BASELINE_ERROR_POLICIES['sympy__sympy-18835'],
    ),
})
REVIEWED_TASK_PROFILES = MappingProxyType({
    profile.pins.task_id: profile for profile in REVIEWED_RUNNER_PROFILES.values()
})
_PROFILE_SEAL_TOKENS = {key: object() for key in REVIEWED_RUNNER_PROFILES}


def reviewed_runner_profile_for_task(task: NativeTaskSpec) -> NoTlsRunnerProfile | None:
    """Return the closed reviewed runner profile matching task, or None."""
    if type(task) is not NativeTaskSpec:
        raise ValueError('An externally prepared native task spec is required')
    profile = REVIEWED_TASK_PROFILES.get(task.instance_id)
    if profile is None:
        return None
    if profile.expected_row_sha256 is not None and task.row_sha256 != profile.expected_row_sha256:
        return None
    return profile


def canonical_runner_profile(profile: object) -> NoTlsRunnerProfile:
    """Require an exact identity match from the closed reviewed profile registry."""
    if not any(profile is item for item in REVIEWED_RUNNER_PROFILES.values()):
        raise ValueError('canonical_runner_profile_required')
    canonical_pins(profile.pins)
    return profile


class GenericNoTlsNativeRunner:
    """Shared durable-owner native verifier for closed reviewed NoTLS profiles."""

    _PROFILE: NoTlsRunnerProfile | None = None

    def __init__(
        self,
        profile: NoTlsRunnerProfile,
        task: NativeTaskSpec,
        identity: RunIdentity,
        *,
        baseline_root,
        generation_root,
        control_root,
        runtime_root,
        lease: dict,
        owner_root,
        expected_model_tree_sha256: str,
        prepare_candidate,
        expected_image: str,
        extra_permits_check=None,
        pandas_root: Path | None = None,
    ):
        profile = canonical_runner_profile(profile)
        if pandas_root is not None:
            native_xarray4094.pandas_bind(profile.pins, pandas_root)
            for path in (baseline_root, generation_root, control_root, runtime_root, owner_root):
                other = Path(path).resolve()
                if pandas_root.is_relative_to(other) or other.is_relative_to(pandas_root):
                    raise ValueError('overlapping_pandas_root')
        if type(task) is not NativeTaskSpec or task.instance_id != profile.pins.task_id:
            raise ValueError(f'Fixed {profile.display_name} task spec required')
        if type(expected_image) is not str or expected_image != profile.pins.image:
            raise ValueError('Pinned runner image required')
        if (type(expected_model_tree_sha256) is not str
                or not re.fullmatch(r'[a-f0-9]{64}', expected_model_tree_sha256)):
            raise ValueError('Pinned baseline tree sha256 required')
        if not callable(prepare_candidate):
            raise ValueError('Candidate preparation callable required')
        self._pandas_root = pandas_root
        self._prepare_candidate = prepare_candidate
        self._expected_image = expected_image
        self._expected_model_tree_sha256 = expected_model_tree_sha256
        self._extra_permits_check = extra_permits_check
        self._init_common(
            profile=profile,
            observed_task=task,
            identity=identity,
            baseline_root=baseline_root,
            generation_root=generation_root,
            control_root=control_root,
            runtime_root=runtime_root,
            lease=lease,
            owner_root=owner_root,
            expected_model_tree_sha256=expected_model_tree_sha256,
        )

    def _active_profile(self) -> NoTlsRunnerProfile:
        profile = type(self)._PROFILE if type(self) is not GenericNoTlsNativeRunner else getattr(self, '_profile', None)
        return canonical_runner_profile(profile)

    def _init_common(
        self,
        *,
        profile: NoTlsRunnerProfile,
        observed_task: NativeTaskSpec,
        identity: RunIdentity,
        baseline_root,
        generation_root,
        control_root,
        runtime_root,
        lease: dict,
        owner_root,
        expected_model_tree_sha256: str,
        overlap_error: str | None = None,
        inputs_error: str | None = None,
        owner_error: str | None = None,
    ) -> None:
        profile = canonical_runner_profile(profile)
        self._profile = profile
        if (type(observed_task) is not NativeTaskSpec
                or observed_task.instance_id != profile.pins.task_id
                or (profile.expected_row_sha256 is not None
                    and observed_task.row_sha256 != profile.expected_row_sha256)):
            raise ValueError(inputs_error or f'Fixed {profile.display_name} task spec required')
        self._observed_task = observed_task
        self._pinned_observed_task = observed_task
        pins = profile.pins
        self._roots = tuple(
            native_nontls_lease.ordinary(path, pins=pins)
            for path in (baseline_root, generation_root, control_root, runtime_root, owner_root)
        )
        self._baseline, self.generation_root, self._control, self.runtime_root, self._owner_root = self._roots
        if any(a == b or a in b.parents or b in a.parents
               for i, a in enumerate(self._roots) for b in self._roots[i + 1:]):
            raise ValueError(overlap_error or f'{profile.display_name} runner roots overlap')
        if (type(identity) is not RunIdentity
                or identity.task_id != pins.task_id
                or identity.workspace.canonical_root != str(self.generation_root)
                or any(tree_fingerprint(path, max_entries=profile.candidate_policy.max_entries) != expected_model_tree_sha256
                       for path in (self._baseline, self.generation_root))):
            raise ValueError(inputs_error or f'{profile.display_name} runner inputs changed')
        self._lease = lease
        self._owner = lease.get('owner') if type(lease) is dict else None
        self._identity = identity
        self._deadlines = lease.get('_deadlines') if type(lease) is dict else None
        if not self._owner_active():
            raise ValueError(owner_error or f'{profile.display_name} owner lease required')
        self._control.mkdir()
        self._observer = self._control / 'observer'
        self.spec = self._spec = native_observer_spec(self._observer, timeout_seconds=profile.check_seconds)
        self._attempt = None
        self._seen: set[str] = set()
        self._receipts: list[dict] = []
        self._native = []
        self._mapping = ()
        self._environment = None

    def _owner_active(self) -> bool:
        profile = self._active_profile()
        pins = profile.pins
        lease = self._lease
        return (
            type(lease) is dict
            and lease.get('_pins') is pins
            and lease.get('_active') is True
            and lease.get('closed') is False
            and lease.get('owner') == self._owner
            and lease.get('creation_in_flight') is False
            and lease.get('creation_unknown') is False
            and native_nontls_lease.ordinary(lease['directory'], pins=pins) == self._owner_root
            and lease.get('_deadlines') == self._deadlines == (lease.get('deadline'), lease.get('cleanup_deadline'))
            and time.monotonic() < lease['deadline']
            and native_nontls_lease.recover(self._owner_root, pins=pins)['status'] == 'OWNER_ACTIVE'
        )

    def _permits_common(
        self,
        spec,
        workspace_root,
        *,
        expected_model_tree_sha256: str,
        extra_check=None,
    ) -> bool:
        try:
            profile = self._active_profile()
            pins = profile.pins
            return (
                self.spec == self._spec
                and self.run.__func__ is type(self).run
                and type(spec.timeout_seconds) in (int, float)
                and 0 < spec.timeout_seconds <= profile.check_seconds
                and replace(spec, timeout_seconds=profile.check_seconds) == self._spec
                and native_nontls_lease.ordinary(workspace_root, pins=pins) == self.generation_root
                and tuple(native_nontls_lease.ordinary(p, pins=pins) for p in self._roots) == self._roots
                and self._roots == (self._baseline, self.generation_root, self._control, self.runtime_root, self._owner_root)
                and type(self._observed_task) is NativeTaskSpec
                and self._observed_task == self._pinned_observed_task
                and self._observed_task.instance_id == pins.task_id
                and (profile.expected_row_sha256 is None
                     or self._observed_task.row_sha256 == profile.expected_row_sha256)
                and (extra_check is None or bool(extra_check()))
                and tree_fingerprint(self._baseline, max_entries=profile.candidate_policy.max_entries) == expected_model_tree_sha256
                and self._owner_active()
            )
        except (AttributeError, KeyError, OSError, TypeError, ValueError):
            return False

    def permits(self, spec, workspace_root) -> bool:
        try:
            profile = self._active_profile()
            expected_sha = self._expected_model_tree_sha256
            expected_image = self._expected_image
            extra = self._extra_permits_check
        except (AttributeError, ValueError):
            return False
        return self._permits_common(
            spec,
            workspace_root,
            expected_model_tree_sha256=expected_sha,
            extra_check=lambda: expected_image == profile.pins.image and (extra is None or bool(extra())),
        )

    def bind_attempt(self, attempt) -> bool:
        if (type(attempt) is not VerificationAttempt
                or attempt.status is not VerificationAttemptStatus.STARTED
                or attempt.run_id != self._identity.run_id
                or attempt.task_id != self._identity.task_id
                or attempt.spec_digest != verification_spec_digest(self._spec)
                or attempt.spec_index != 0
                or attempt.attempt_ordinal != 0
                or attempt.phase not in ('baseline', 'post')
                or not 0 <= attempt.repair_attempt <= 2
                or (attempt.phase == 'baseline' and attempt.repair_attempt != 0)
                or self._attempt is not None
                or attempt.attempt_id in self._seen):
            return False
        self._attempt = attempt
        return True

    def _source(self) -> bytes:
        return capture_tree(
            self.generation_root,
            max_entries=self._active_profile().candidate_policy.max_entries,
        )[1]

    def _unverified(self, spec, *, detail_code: str | None = None) -> VerificationResult:
        display = self._active_profile().display_name
        message = f'Native {display} verification incomplete'
        if (isinstance(detail_code, str)
                and _SAFE_ERROR_CODE.fullmatch(detail_code)
                and not detail_code.startswith('native_receipt=')):
            message = f'{message} ({detail_code})'
        return VerificationResult.create(
            name=spec.name,
            argv=spec.argv,
            cwd=spec.cwd,
            status=VerificationCheckStatus.EXECUTION_ERROR,
            exit_code=None,
            message=message,
        )

    def _run_attempt(
        self,
        spec,
        *,
        prepare_fn,
        expected_image: str,
        observe_fn=None,
    ) -> VerificationResult:
        if observe_fn is None:
            observe_fn = native_nontls_container.observe
        profile = self._active_profile()
        pins = profile.pins
        started = time.monotonic()
        attempt, self._attempt = self._attempt, None
        if attempt is None:
            return self._unverified(spec)
        self._seen.add(attempt.attempt_id)
        if not self.permits(spec, self.generation_root):
            return self._unverified(spec)
        end = min(started + spec.timeout_seconds, self._lease['deadline'])
        receipt = uuid.uuid4().hex
        case = self._control / receipt[:12]
        try:
            case.mkdir()
            sealed = freeze_candidate(self._baseline, self.generation_root, profile.candidate_policy, case / 'snapshot')
            if not sealed.ok:
                code = (sealed.error_code
                        if isinstance(sealed.error_code, str) and _SAFE_ERROR_CODE.fullmatch(sealed.error_code)
                        else 'rejected')
                return self._unverified(spec, detail_code=f'freeze_candidate:{code}')
            prepared = prepare_fn(sealed.snapshot, case / 'prepared', end)
            pandas_root = getattr(self, '_pandas_root', None)
            environment = prepared.environment_sha256
            if pandas_root is not None:
                environment = _sha(f'{environment}:pandas144:{native_xarray4094.TREE_SHA256}'.encode())
            if self._environment is not None and environment != self._environment:
                raise ValueError(f'{profile.display_name} execution environment changed')
            self._environment = environment
            remaining = end - time.monotonic() - profile.observer_reserve_seconds
            if remaining <= 0:
                raise ValueError(f'{profile.display_name} candidate preparation exhausted the deadline')
            observation = observe_fn(
                prepared,
                self._lease,
                pins=pins,
                timeout_seconds=min(remaining, pins.case_limit_seconds),
                execution_deadline=end,
                **({'pandas_root': pandas_root} if pandas_root is not None else {}),
            )
            if pandas_root is not None and observation.get('pandas144_tree_sha256') != native_xarray4094.TREE_SHA256:
                raise ValueError('pandas144_observation_mismatch')
            rejected = observation['status'] == 'CASE_REJECTED' and attempt.phase == 'post'
            if ((observation['status'] != 'OBSERVED' and not rejected)
                    or observation['cleanup_complete'] is not True
                    or observation['creation_unknown']
                    or observation['gate_released'] is not True):
                raise ValueError(f'{profile.display_name} owned container did not complete')
            guest = json.loads((prepared.directory / 'guest-result.json').read_bytes())
            identity = NativeAttemptIdentity(
                self._observed_task.instance_id,
                self._observed_task.row_sha256,
                expected_image,
                self._environment,
                prepared.candidate_sha256,
                receipt,
                attempt.phase,
                attempt.repair_attempt,
            )
            result = observe_native_result(
                self._observed_task,
                identity,
                expected_identity=identity,
                log=guest['native_log'],
                exit_code=guest['exit_code'],
                completed=True,
                cleanup_complete=True,
                directory=self._observer,
                runtime_root=self.runtime_root,
                timeout_seconds=min(profile.observer_timeout_seconds, end - time.monotonic()),
                baseline_error_policy=profile.baseline_error_policy,
            )
            if (result.native is None or result.native.identity != identity
                    or _sha(self._source()) != prepared.candidate_sha256
                    or time.monotonic() >= end):
                return self._unverified(spec)
            verification = result.verification
            if verification.status is VerificationCheckStatus.EXECUTION_ERROR:
                if not self._mapping or not result.native.rejected_post_cases:
                    return self._unverified(spec)
                # Bind the rejected observation without manufacturing a passing report.
                verification = replace(self._unverified(spec), message='native_receipt=' + receipt)
            elif rejected or self._mapping not in ((), result.case_mapping):
                return self._unverified(spec)
            else:
                self._mapping = result.case_mapping
            summary = asdict(VerificationSummary.from_result(verification))
            self._native.append(result.native)
            self._receipts.append({
                'receipt_id': receipt,
                'source_hash': prepared.candidate_sha256,
                'result_digest': _sha(json.dumps(summary, sort_keys=True, default=str).encode()),
            })
            return verification
        except OSError as error:
            return self._unverified(spec, detail_code=_safe_os_error_code(error))
        except (ValueError, TypeError, KeyError):
            return self._unverified(spec)

    def run(self, spec) -> VerificationResult:
        return self._run_attempt(
            spec,
            prepare_fn=self._prepare_candidate,
            expected_image=self._active_profile().pins.image,
        )

    def _bind_attempts_common(
        self,
        result,
        *,
        runtime_root,
        expected_image: str,
        cleanup_error_message: str | None = None,
        bind_fn=None,
    ):
        if bind_fn is None:
            bind_fn = bind_native_receipts
        profile = self._active_profile()
        if (type(self._observed_task) is not NativeTaskSpec
                or self._observed_task != self._pinned_observed_task
                or self._observed_task.instance_id != profile.pins.task_id
                or (profile.expected_row_sha256 is not None
                    and self._observed_task.row_sha256 != profile.expected_row_sha256)
                or expected_image != profile.pins.image):
            raise ValueError(f'{profile.display_name} runner identity changed')
        recovery = native_nontls_lease.recover(self._owner_root, pins=profile.pins)
        if not native_nontls_lease.recovery_confirmed(recovery):
            raise ValueError(cleanup_error_message or f'{profile.display_name} resource cleanup unconfirmed')
        sealed_count = self.sealed_container_count()
        allow_uncreated = (
            sealed_count is not None
            and sealed_count == len(self._receipts) == len(self._native)
        )
        return bind_fn(
            result,
            spec=self._observed_task,
            runtime_root=runtime_root,
            configured_runtime_root=self.runtime_root,
            generation_root=self.generation_root,
            receipts=self._receipts,
            native_attempts=tuple(self._native),
            source_reader=self._source,
            receipt_prefix='native_receipt=',
            case_mapping=self._mapping,
            expected_image=expected_image,
            expected_environment_sha256=self._environment,
            baseline_error_policy=profile.baseline_error_policy,
            allow_uncreated_terminal_error=allow_uncreated,
        )

    @property
    def observed_attempts(self):
        """Immutable observations for reporting. Only bind_attempts can attest them."""
        return tuple(self._native)

    def bind_attempts(self, result, *, runtime_root):
        profile = self._active_profile()
        if self._expected_image != profile.pins.image:
            raise ValueError(f'{profile.display_name} runner identity changed')
        return self._bind_attempts_common(
            result,
            runtime_root=runtime_root,
            expected_image=profile.pins.image,
        )

    def sealed_container_count(self) -> int | None:
        pins = self._active_profile().pins
        return native_nontls_lease.sealed_container_count(
            self._lease, directory=self._owner_root, pins=pins, owner=self._owner,
            deadlines=self._deadlines, token=_PROFILE_SEAL_TOKENS[pins.key],
        )

    def terminal_journal_matches(self) -> bool:
        return self.sealed_container_count() is not None

    def finalize_resources(self) -> dict[str, str]:
        """Close this original active owner before durable graph END, without replay."""
        profile = self._active_profile()
        pins = profile.pins
        seal_token = _PROFILE_SEAL_TOKENS[pins.key]
        result = {'profile': pins.key, 'status': 'UNKNOWN', 'code': 'cleanup_unknown'}
        try:
            lease = self._lease
            if (type(lease) is not dict
                    or lease.get('_pins') is not pins
                    or lease.get('_active') is not True
                    or not self._owner
                    or lease.get('owner') != self._owner
                    or native_nontls_lease.ordinary(lease['directory'], pins=pins) != self._owner_root
                    or type(self._deadlines) is not tuple
                    or len(self._deadlines) != 2
                    or lease.get('_deadlines') != self._deadlines
                    or (lease.get('deadline'), lease.get('cleanup_deadline')) != self._deadlines):
                result['code'] = 'owner_identity_changed'
                return result
            report = native_nontls_lease.seal_terminal(
                lease,
                pins=pins,
                cleanup_deadline=self._deadlines[1],
                token=seal_token,
            )
            containers = lease.get('containers')
            if (report.get('status') == 'CLEANED'
                    and report.get('cleanup_complete') is True
                    and lease.get('closed') is True
                    and lease.get('cleanup_complete') is True
                    and lease.get('creation_unknown') is False
                    and lease.get('creation_in_flight') is False
                    and type(containers) is list
                    and all(row.get('removed') is True for row in containers)
                    and native_nontls_lease.terminal_owner_is_sealed(
                        lease, pins=pins, token=seal_token
                    )):
                result.update(status='CLEANED', code='owner_sealed')
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            result['code'] = 'cleanup_seal_failed'
        return result
