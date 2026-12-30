"""Concrete Xarray4493 native verification; graph admission remains separate."""
from dataclasses import asdict,replace
from pathlib import Path
import json
import math
import time
import uuid
from agent.evaluation import native_nontls_lease as ownership
from agent.evaluation.native_task_spec import NativeTaskSpec
from agent.evaluation.native_nontls_profile import XARRAY4493
from agent.evaluation.native_xarray4493 import profile,candidate,execution
from agent.evaluation.native_xarray4493.export import capture
from agent.evaluation.native_xarray4493 import container
from agent.evaluation.native_xarray4493.container import recover_xarray4493
from agent.evaluation.native_observer import NativeObserverResult,native_observer_spec,observe_native_result
from agent.evaluation.native_receipts import bind_native_receipts
from agent.evaluation.native_result import NativeAttemptIdentity,NativeAttemptResult
from agent.evaluation.repository_candidate import freeze_candidate
from agent.runtime import RunIdentity
from agent.workspace import has_single_regular_file_link
from agent.verification.contracts import (VerificationResult,VerificationCheckStatus,
    VerificationAttempt,VerificationAttemptStatus,VerificationSummary,verification_spec_digest)

ATTEMPT_SECONDS=600


def _ordinary(path):
    return ownership.ordinary(path,pins=XARRAY4493)


def runner_identity(*,execution_deadline):
    """Bind native execution and the code which turns evidence into receipts."""
    agent=Path(__file__).resolve().parents[1];project=agent.parent
    result={'agent/'+name:digest for name,digest in execution.host_identity(execution_deadline=execution_deadline).items()}
    paths=[agent/'evaluation'/name for name in ('native_xarray4493_runner.py',
        'native_observer.py','native_result.py','native_receipts.py','attempt_receipts.py',
        'native_runner.py','native_graph.py','repository_runtime.py')]
    paths += list((agent/'verification').glob('*.py'))+list((agent/'artifacts').glob('*.py'))
    paths += list((agent/'runtime').glob('*.py'))
    paths += [agent/'graph.py',agent/'outcome.py',project/'pyproject.toml',project/'uv.lock']
    if len(paths)>128:raise ValueError('bounded_Xarray_runner_sources_required')
    for path in paths:
        profile.check_deadline(execution_deadline)
        if (any(p.is_symlink() or p.is_junction() for p in (path,*path.parents))
                or not has_single_regular_file_link(path) or path.stat().st_size>2*1024*1024):
            raise ValueError('unsafe_Xarray_runner_implementation')
        result[path.relative_to(project).as_posix()]=profile.sha(path.read_bytes())
    profile.check_deadline(execution_deadline)
    return result


def _validate_observer_result(result,task,identity,exit_code):
    """Reject malformed or crossed public observer evidence before publication."""
    if (type(result) is not NativeObserverResult or type(result.native) is not NativeAttemptResult
            or not result.native.valid or result.native.identity!=identity
            or type(result.verification) is not VerificationResult):
        raise ValueError('Xarray_native_observer_rejected')
    roster=task.fail_to_pass+task.pass_to_pass;mapping=result.case_mapping
    native_cases=result.native.parsed.cases
    if (tuple(node for node,status in native_cases)!=roster
            or any(status not in ('PASSED','FAILED') for node,status in native_cases)
            or type(mapping) is not tuple or len(mapping)!=len(roster)
            or any(type(row) is not tuple or len(row)!=2 or any(type(v) is not str for v in row) for row in mapping)
            or tuple(node for node,target in mapping)!=roster
            or len({target for node,target in mapping})!=len(roster)):
        raise ValueError('Xarray_complete_unique_observer_mapping_required')
    verification=result.verification;report=verification.report
    expected_status=VerificationCheckStatus.PASS if exit_code==0 else VerificationCheckStatus.FAIL
    expected={target:('pass' if status=='PASSED' else 'fail')
              for (_,target),(_,status) in zip(mapping,native_cases)}
    if (verification.status is not expected_status or verification.exit_code!=exit_code
            or verification.message!='native_receipt='+identity.attempt_id or report is None
            or set(report.case_map)!=set(expected)
            or any(case.status.value!=expected[case.case_id] for case in report.cases)):
        raise ValueError('Xarray_observer_receipt_or_report_mismatch')


class NativeXarray4493Runner:
    def __init__(self,task,identity,*,baseline_root,generation_root,control_root,
                 runtime_root,materials_root,material_manifest,test_patch,lease,
                 owner_root,execution_deadline):
        if type(task) is not NativeTaskSpec or profile.sha(profile.encoded(asdict(task)))!=profile.SPEC:
            raise ValueError('Fixed Xarray spec required')
        if type(execution_deadline) not in (int,float) or not math.isfinite(execution_deadline):
            raise ValueError('finite_xarray4493_data_deadline_required')
        now=time.monotonic()
        if not now < execution_deadline <= now + XARRAY4493.lease_limit_seconds:
            if execution_deadline <= now:
                raise ValueError('xarray4493_data_deadline')
            raise ValueError('bounded_original_Xarray_deadline_required')
        if type(identity) is not RunIdentity:raise ValueError('Fixed Xarray run identity required')
        roots=tuple(_ordinary(p) for p in (baseline_root,generation_root,control_root,runtime_root,owner_root,materials_root))
        if any(a==b or a in b.parents or b in a.parents for i,a in enumerate(roots) for b in roots[i+1:]):
            raise ValueError('Native Xarray roots overlap')
        self.baseline_root,self.generation_root,self.root,self.runtime_root,self.owner_root,self.materials_root=roots
        self._end=execution_deadline
        if (identity.task_id!=task.instance_id or identity.workspace.canonical_root!=str(self.generation_root)
                or profile.sha(capture(self.baseline_root,execution_deadline=self._end)[1])!=profile.BASELINE
                or profile.sha(capture(self.generation_root,execution_deadline=self._end)[1])!=profile.BASELINE):
            raise ValueError('Native Xarray source/identity mismatch')
        if (lease.get('_pins') is not XARRAY4493 or not lease.get('_active') or lease['closed']
                or lease.get('creation_unknown') or lease.get('creation_in_flight')
                or _ordinary(lease['directory'])!=self.owner_root
                or lease.get('_deadlines')!=(self._end,self._end+15)
                or (lease.get('deadline'),lease.get('cleanup_deadline'))!=lease['_deadlines']
                or recover_xarray4493(self.owner_root)['status']!='OWNER_ACTIVE'):
            raise ValueError('Original active Xarray owner required')
        if type(test_patch) is not bytes or profile.sha(test_patch)!=profile.TEST_PATCH:
            raise ValueError('Fixed Xarray test patch required')
        if type(material_manifest) is not bytes or profile.sha(material_manifest)!=profile.MATERIAL_MANIFEST:
            raise ValueError('Fixed Xarray material manifest required')
        self.task,self.identity,self.lease=task,identity,lease
        self.test_patch,self.material_manifest=test_patch,material_manifest
        self.policy=candidate.fixed_policy();self._roots=roots;self._owner=lease['owner']
        self._identity=identity;self._deadlines=lease['_deadlines']
        self._code=runner_identity(execution_deadline=self._end)
        self.root.mkdir(exist_ok=False)
        self.execution_root=self.root/'observer'
        self.spec=native_observer_spec(self.execution_root,timeout_seconds=ATTEMPT_SECONDS)
        self._spec,self._run=self.spec,self.run
        self._pending=None;self._seen=set();self._next_phase=('baseline',0)
        self.receipts,self.native_attempts,self.case_mapping=[],[],()
        self.environment_sha=None;self.execution_environment_sha=None

    def permits(self,spec,workspace_root):
        try:
            return (self.spec==self._spec and replace(spec,timeout_seconds=ATTEMPT_SECONDS)==self._spec
                and type(spec.timeout_seconds) in (int,float) and 0<spec.timeout_seconds<=ATTEMPT_SECONDS
                and self.run==self._run and self.identity==self._identity
                and _ordinary(workspace_root)==self.generation_root
                and self._roots==(self.baseline_root,self.generation_root,self.root,self.runtime_root,self.owner_root,self.materials_root)
                and type(self.task) is NativeTaskSpec and profile.sha(profile.encoded(asdict(self.task)))==profile.SPEC
                and self.policy==candidate.fixed_policy() and profile.sha(self.test_patch)==profile.TEST_PATCH
                and profile.sha(self.material_manifest)==profile.MATERIAL_MANIFEST
                and runner_identity(execution_deadline=self._end)==self._code
                and profile.sha(capture(self.baseline_root,execution_deadline=self._end)[1])==profile.BASELINE
                and self.lease.get('_pins') is XARRAY4493 and self.lease.get('_active') and not self.lease['closed']
                and self.lease['owner']==self._owner and _ordinary(self.lease['directory'])==self.owner_root
                and self.lease.get('_deadlines')==self._deadlines==(self._end,self._end+15)
                and (self.lease['deadline'],self.lease['cleanup_deadline'])==self._deadlines
                and not self.lease['creation_unknown'] and not self.lease['creation_in_flight']
                and time.monotonic()<self._end and recover_xarray4493(self.owner_root)['status']=='OWNER_ACTIVE')
        except (OSError,ValueError,TypeError,KeyError,AttributeError):return False

    def bind_attempt(self,attempt):
        if (type(attempt) is not VerificationAttempt or attempt.status is not VerificationAttemptStatus.STARTED
                or self._next_phase!=(attempt.phase,attempt.repair_attempt)
                or attempt.run_id!=self.identity.run_id or attempt.task_id!=self.task.instance_id
                or attempt.spec_digest!=verification_spec_digest(self.spec)
                or attempt.spec_index!=0 or attempt.attempt_ordinal!=0
                or attempt.attempt_id in self._seen or self._pending is not None):
            return False
        self._pending=attempt
        return True

    def run(self,spec):
        started=time.monotonic();attempt,self._pending=self._pending,None
        if attempt is None:return self._error(spec)
        self._seen.add(attempt.attempt_id);self._next_phase=None
        if not self.permits(spec,self.generation_root):return self._error(spec)
        end=min(started+spec.timeout_seconds,self._end)
        try:
            source_sha=profile.sha(capture(self.generation_root,execution_deadline=end)[1])
            if attempt.phase=='baseline' and source_sha!=profile.BASELINE:
                raise ValueError('fixed_Xarray_baseline_required')
            receipt=uuid.uuid4().hex;case=self.root/receipt[:12];case.mkdir(exist_ok=False)
            frozen=freeze_candidate(self.baseline_root,self.generation_root,self.policy,case/'s')
            profile.check_deadline(end)
            if not frozen.ok or frozen.snapshot.tree_sha256!=source_sha:
                raise ValueError('Xarray_candidate_rejected_or_changed')
            prepared=execution.prepare_execution(frozen.snapshot,self.policy,baseline_root=self.baseline_root,
                task=self.task,test_patch=self.test_patch,material_manifest=self.material_manifest,
                materials_root=self.materials_root,directory=case/'p',execution_deadline=self._end,
                operation_deadline=end)
            if type(prepared) is not execution.PreparedXarrayExecution or prepared.execution_deadline!=self._end:
                raise ValueError('original_Xarray_prepared_execution_required')
            if self.execution_environment_sha is None:
                self.execution_environment_sha=prepared.environment_sha256
                self.environment_sha=profile.sha(profile.encoded({'execution_environment':prepared.environment_sha256,
                    'runner_host_code':self._code}))
            elif prepared.environment_sha256!=self.execution_environment_sha:
                raise ValueError('Xarray_baseline_post_environment_changed')
            remaining=end-time.monotonic()
            if remaining<=60:raise ValueError('Xarray_preparation_exhausted_attempt')
            observed=container.observe(prepared,self.lease,execution_deadline=self._end,
                timeout_seconds=min(360,remaining-60))
            if (type(observed) is not dict or observed.get('status')!='OBSERVED' or observed.get('cleanup_complete') is not True
                    or observed.get('creation_unknown') is not False or observed.get('gate_released') is not True):
                raise ValueError('Xarray_execution_incomplete')
            profile.check_deadline(end)
            guest=json.loads((prepared.directory/'guest-result.json').read_bytes())
            if (type(guest) is not dict or guest.get('candidate_sha256')!=source_sha or guest.get('environment_sha256')!=self.execution_environment_sha):
                raise ValueError('Xarray_observation_identity_changed')
            native_identity=NativeAttemptIdentity(self.task.instance_id,self.task.row_sha256,profile.IMAGE,
                self.environment_sha,source_sha,receipt,attempt.phase,attempt.repair_attempt)
            remaining=end-time.monotonic()
            if remaining<=0:raise ValueError('Xarray_observer_attempt_deadline')
            result=observe_native_result(self.task,native_identity,expected_identity=native_identity,
                log=guest['native_log'],exit_code=guest.get('exit_code'),completed=guest.get('phase')=='completed',
                cleanup_complete=observed['cleanup_complete'],directory=self.execution_root,
                runtime_root=self.runtime_root,timeout_seconds=min(30,remaining))
            _validate_observer_result(result,self.task,native_identity,guest.get('exit_code'))
            if (profile.sha(self._source(execution_deadline=end))!=source_sha
                    or runner_identity(execution_deadline=end)!=self._code
                    or self.case_mapping and result.case_mapping!=self.case_mapping):
                raise ValueError('Xarray_final_source_or_mapping_changed')
            profile.check_deadline(end)
            self.case_mapping=result.case_mapping
            self.native_attempts.append(result.native)
            self.receipts.append({'receipt_id':receipt,'source_hash':source_sha,
                'result_digest':profile.sha(json.dumps(asdict(VerificationSummary.from_result(result.verification)),
                    sort_keys=True,default=str).encode())})
            if attempt.phase=='baseline':self._next_phase=('post',0)
            else:
                baseline=dict(self.native_attempts[0].parsed.cases)
                regression=any(baseline[node]=='PASSED' and status=='FAILED' for node,status in result.native.parsed.cases)
                if regression and attempt.repair_attempt<2:self._next_phase=('post',attempt.repair_attempt+1)
            return result.verification
        except (OSError,ValueError,TypeError,KeyError,AttributeError):return self._error(spec)

    def _source(self,*,execution_deadline=None):
        end=self._end if execution_deadline is None else execution_deadline
        if end>self._end:raise ValueError('original_Xarray_source_deadline_required')
        return capture(self.generation_root,execution_deadline=end)[1]

    def bind_attempts(self,result,*,runtime_root):
        if (not ownership.xarray4493_owner_is_sealed(self.lease)
                or self.lease.get('cleanup_complete') is not True or self.lease.get('closed') is not True
                or self.lease.get('creation_unknown') or self.lease.get('creation_in_flight')
                or self.lease.get('_deadlines')!=self._deadlines
                or runner_identity(execution_deadline=self._end)!=self._code
                or not ownership.recovery_confirmed(recover_xarray4493(self.owner_root))):
            raise ValueError('Global Xarray cleanup or source audit incomplete')
        sealed_count=self.sealed_container_count()
        allow_uncreated=(sealed_count is not None
                         and sealed_count==len(self.receipts)==len(self.native_attempts))
        return bind_native_receipts(result,spec=self.task,runtime_root=runtime_root,
            configured_runtime_root=self.runtime_root,generation_root=self.generation_root,
            receipts=self.receipts,native_attempts=tuple(self.native_attempts),source_reader=self._source,
            receipt_prefix='native_receipt=',case_mapping=self.case_mapping,expected_image=profile.IMAGE,
            expected_environment_sha256=self.environment_sha,
            allow_uncreated_terminal_error=allow_uncreated)

    def sealed_container_count(self) -> int | None:
        return ownership.sealed_container_count(
            self.lease, directory=self.owner_root, pins=XARRAY4493, owner=self._owner,
            deadlines=self._deadlines, token=None,
        )

    def terminal_journal_matches(self) -> bool:
        return self.sealed_container_count() is not None

    def finalize_resources(self):
        """Close this original active owner before durable graph END, without replay."""
        result={'profile':'xarray4493','status':'UNKNOWN','code':'cleanup_unknown'}
        try:
            lease=self.lease
            if (lease.get('_pins') is not XARRAY4493 or lease.get('_active') is not True
                    or lease.get('owner')!=self._owner or _ordinary(lease['directory'])!=self.owner_root
                    or lease.get('_deadlines')!=self._deadlines or self._deadlines!=(self._end,self._end+15)
                    or (lease.get('deadline'),lease.get('cleanup_deadline'))!=self._deadlines):
                result['code']='owner_identity_changed';return result
            # Cleanup's original E+15 horizon is allowed to outlive E; it grants no execution.
            try:
                code_matches=runner_identity(execution_deadline=self._deadlines[1])==self._code
                identity_code='source_identity_changed'
            except (OSError,ValueError,TypeError,KeyError,AttributeError):
                code_matches=False;identity_code='source_identity_unverified'
            if not code_matches:result['code']=identity_code
            report=ownership.seal_xarray4493(lease)
            if code_matches and report.get('status')=='CLEANED' and report.get('cleanup_complete') is True:
                result.update(status='CLEANED',code='owner_sealed')
        except (OSError,ValueError,TypeError,KeyError,AttributeError):
            if not result['code'].startswith('source_identity_'):result['code']='cleanup_seal_failed'
        return result

    def _error(self,spec):
        spec=self._spec
        return VerificationResult.create(name=spec.name,argv=spec.argv,cwd=spec.cwd,
            status=VerificationCheckStatus.EXECUTION_ERROR,exit_code=None,
            message='Native Xarray execution could not be verified')
