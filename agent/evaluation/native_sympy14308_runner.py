"""Run fixed SymPy 14308 verification attempts and bind the original receipts."""
from dataclasses import asdict, replace
from hashlib import sha256
import json
from pathlib import Path
import time
import uuid

from agent.evaluation import native_nontls_lease as ownership
from agent.evaluation.native_nontls_container import observe
from agent.evaluation.native_nontls_profile import SYMPY14308
from agent.evaluation.native_observer import native_observer_spec, observe_native_result
from agent.evaluation.native_receipts import bind_native_receipts
from agent.evaluation.native_result import NativeAttemptIdentity
from agent.evaluation.native_sympy14308.candidate import prepare_candidate
from agent.evaluation.native_sympy14308_materials import MODEL_TREE_SHA256, RUNTIME_IMAGE, Sympy14308Materials
from agent.evaluation.repository_candidate import CandidatePolicy, freeze_candidate
from agent.evaluation.repository_observer import capture_tree, tree_fingerprint
from agent.runtime import RunIdentity
from agent.verification.contracts import (
    VerificationAttempt, VerificationAttemptStatus, VerificationCheckStatus, VerificationResult, VerificationSummary,
    verification_spec_digest,
)


POLICY = CandidatePolicy(editable_prefixes=('sympy',), protected_paths=('.git','tests'))
CHECK_SECONDS = 300
_SYMPY14308_TERMINAL_SEALED = object()


def _ordinary(path):
    return ownership.ordinary(path, pins=SYMPY14308)


def _sha(data):
    return sha256(data).hexdigest()


class NativeSympy14308Runner:
    def __init__(self, materials, identity, *, baseline_root, generation_root, control_root, runtime_root, lease, owner_root):
        if type(materials) is not Sympy14308Materials or type(identity) is not RunIdentity or identity.task_id != SYMPY14308.task_id:
            raise ValueError('Fixed SymPy 14308 inputs required')
        self._roots = tuple(map(_ordinary, (baseline_root,generation_root,control_root,runtime_root,owner_root)))
        self._baseline,self.generation_root,self._control,self.runtime_root,self._owner_root = self._roots
        if (any(a==b or a in b.parents or b in a.parents for index,a in enumerate(self._roots) for b in self._roots[index+1:])
                or identity.workspace.canonical_root != str(self.generation_root)
                or any(tree_fingerprint(p)!=MODEL_TREE_SHA256 for p in (self._baseline,self.generation_root))):
            raise ValueError('Fixed, disjoint SymPy roots required')
        self._lease,self._owner,self._identity = lease,lease.get('owner'),identity
        self._deadlines = lease.get('_deadlines')
        if not self._owner_active():
            raise ValueError('Active SymPy owner required')
        self._materials,self._task = materials,materials.task
        self._control.mkdir()
        self._observer = self._control/'observer'
        self.spec = self._spec = native_observer_spec(self._observer, timeout_seconds=CHECK_SECONDS)
        self._pending, self._seen = None, set()
        self._native, self._receipts, self._mapping, self._environment = [], [], (), None

    def _owner_active(self):
        lease = self._lease
        return (lease.get('_pins') is SYMPY14308 and lease.get('_active') is True and lease['closed'] is False
                and lease['owner']==self._owner and _ordinary(lease['directory'])==self._owner_root
                and lease['creation_unknown'] is False and lease['creation_in_flight'] is False
                and lease['_deadlines']==self._deadlines==(lease['deadline'],lease['cleanup_deadline']) and time.monotonic()<lease['deadline']
                and ownership.recover(self._owner_root,pins=SYMPY14308)['status']=='OWNER_ACTIVE')

    def permits(self,spec,workspace_root):
        try:
            return (self.spec==self._spec and self.run.__func__ is NativeSympy14308Runner.run
                    and type(spec.timeout_seconds) in (int,float) and 0<spec.timeout_seconds<=CHECK_SECONDS
                    and replace(spec,timeout_seconds=CHECK_SECONDS)==self._spec and _ordinary(workspace_root)==self.generation_root
                    and tuple(map(_ordinary,self._roots))==self._roots
                    and self._roots==(self._baseline,self.generation_root,self._control,self.runtime_root,self._owner_root)
                    and tree_fingerprint(self._baseline)==MODEL_TREE_SHA256 and self._owner_active())
        except (AttributeError, KeyError, OSError, TypeError, ValueError):
            return False

    def bind_attempt(self,attempt):
        if (type(attempt) is not VerificationAttempt or attempt.status is not VerificationAttemptStatus.STARTED
                or attempt.run_id!=self._identity.run_id or attempt.task_id!=self._identity.task_id
                or attempt.spec_digest!=verification_spec_digest(self._spec) or attempt.spec_index!=0 or attempt.attempt_ordinal!=0
                or attempt.phase not in ('baseline','post') or not 0<=attempt.repair_attempt<=2
                or attempt.phase=='baseline' and attempt.repair_attempt!=0
                or self._pending is not None or attempt.attempt_id in self._seen):
            return False
        self._pending = attempt
        return True

    def _source(self):
        return capture_tree(self.generation_root)[1]

    def run(self,spec):
        started=time.monotonic()
        attempt,self._pending=self._pending,None
        if attempt is None:
            return self._error(spec)
        self._seen.add(attempt.attempt_id)
        if not self.permits(spec,self.generation_root):
            return self._error(spec)
        deadline=min(started+spec.timeout_seconds,self._lease['deadline'])
        receipt=uuid.uuid4().hex
        case=self._control/receipt[:12]
        try:
            case.mkdir()
            frozen=freeze_candidate(self._baseline,self.generation_root,POLICY,case/'snapshot')
            if not frozen.ok:
                raise ValueError('SymPy candidate seal rejected')
            prepared=prepare_candidate(frozen.snapshot,self._materials,baseline_root=self._baseline,
                                       directory=case/'prepared',execution_deadline=deadline)
            if self._environment is not None and self._environment!=prepared.environment_sha256:
                raise ValueError('SymPy environment changed between verification attempts')
            self._environment=prepared.environment_sha256
            remaining=deadline-time.monotonic()-35
            if remaining<=0:
                raise ValueError('SymPy preparation consumed the verification deadline')
            status=observe(prepared,self._lease,pins=SYMPY14308,timeout_seconds=min(remaining,SYMPY14308.case_limit_seconds),
                           execution_deadline=deadline)
            if (status['status']!='OBSERVED' or not status['cleanup_complete'] or status['creation_unknown']
                    or not status['gate_released']):
                raise ValueError('SymPy native execution incomplete')
            guest=json.loads((prepared.directory/'guest-result.json').read_bytes())
            identity=NativeAttemptIdentity(self._task.instance_id,self._task.row_sha256,RUNTIME_IMAGE,self._environment,
                                           prepared.candidate_sha256,receipt,attempt.phase,attempt.repair_attempt)
            result=observe_native_result(self._task,identity,expected_identity=identity,log=guest['native_log'],
                exit_code=guest['exit_code'],completed=True,cleanup_complete=True,directory=self._observer,
                runtime_root=self.runtime_root,timeout_seconds=min(30,deadline-time.monotonic()))
            if (result.verification.status is VerificationCheckStatus.EXECUTION_ERROR or result.native is None
                    or self._mapping not in ((),result.case_mapping) or _sha(self._source())!=prepared.candidate_sha256
                    or time.monotonic()>=deadline):
                return self._error(spec)
            summary=asdict(VerificationSummary.from_result(result.verification))
            self._native.append(result.native)
            self._mapping=result.case_mapping
            self._receipts.append({'receipt_id':receipt,'source_hash':prepared.candidate_sha256,
                'result_digest':_sha(json.dumps(summary,sort_keys=True,default=str).encode())})
            return result.verification
        except (KeyError,OSError,TypeError,ValueError):
            return self._error(spec)

    def bind_attempts(self,result,*,runtime_root):
        if ownership.recover(self._owner_root,pins=SYMPY14308)['status']!='CLEANED':
            raise ValueError('SymPy resource cleanup unconfirmed')
        return bind_native_receipts(result,spec=self._task,runtime_root=runtime_root,configured_runtime_root=self.runtime_root,
            generation_root=self.generation_root,receipts=self._receipts,native_attempts=tuple(self._native),
            source_reader=self._source,receipt_prefix='native_receipt=',case_mapping=self._mapping,
            expected_image=RUNTIME_IMAGE,expected_environment_sha256=self._environment)

    def finalize_resources(self):
        """Close this original active owner before durable graph END, without replay."""
        result = {'profile': 'sympy14308', 'status': 'UNKNOWN', 'code': 'cleanup_unknown'}
        try:
            lease = self._lease
            if (type(lease) is not dict or lease.get('_pins') is not SYMPY14308
                    or lease.get('_active') is not True or not self._owner
                    or lease.get('owner') != self._owner
                    or _ordinary(lease['directory']) != self._owner_root
                    or type(self._deadlines) is not tuple or len(self._deadlines) != 2
                    or lease.get('_deadlines') != self._deadlines
                    or (lease.get('deadline'), lease.get('cleanup_deadline')) != self._deadlines):
                result['code'] = 'owner_identity_changed'
                return result
            report = ownership.seal_terminal(
                lease,
                pins=SYMPY14308,
                cleanup_deadline=self._deadlines[1],
                token=_SYMPY14308_TERMINAL_SEALED,
            )
            containers = lease.get('containers')
            if (report.get('status') == 'CLEANED' and report.get('cleanup_complete') is True
                    and lease.get('closed') is True and lease.get('cleanup_complete') is True
                    and lease.get('creation_unknown') is False and lease.get('creation_in_flight') is False
                    and type(containers) is list and all(row.get('removed') is True for row in containers)
                    and ownership.terminal_owner_is_sealed(
                        lease, pins=SYMPY14308, token=_SYMPY14308_TERMINAL_SEALED
                    )):
                result.update(status='CLEANED', code='owner_sealed')
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            result['code'] = 'cleanup_seal_failed'
        return result

    @staticmethod
    def _error(spec):
        return VerificationResult.create(name=spec.name,argv=spec.argv,cwd=spec.cwd,
            status=VerificationCheckStatus.EXECUTION_ERROR,exit_code=None,message='Native SymPy 14308 verification incomplete')
