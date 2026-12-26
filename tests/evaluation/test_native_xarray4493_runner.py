"""Concrete Xarray runner refuses foreign identities before paths or execution."""
import unittest
import json
import math
from pathlib import Path
import time
import tempfile
import shutil
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch


class ForbiddenRPC(BaseException):
    pass


class XarrayRunnerTests(unittest.TestCase):
    def task(self):
        from agent.evaluation.native_task_spec import prepare_native_task
        root=Path(__file__).resolve().parents[2]
        path=root/'.research-cache/benchmark-20-20261119/prepared/manifest.private.json'
        if not path.is_file():self.skipTest('Pinned real Xarray task absent; no synthetic admission')
        row=json.loads(path.read_bytes())['evaluator_rows']['pydata__xarray-4493']
        return prepare_native_task(row,expected_row_sha256='955abd4a030be374c2d7232b96889a53aa5d06e6239d852fd3f7c123ec252fa1')

    @contextmanager
    def runner_case(self, *, horizon=600):
        from agent.evaluation.native_xarray4493_runner import NativeXarray4493Runner
        from agent.evaluation.native_xarray4493.container import lease_owner
        from agent.runtime import RunIdentity,WorkspaceIdentity
        from agent.verification.contracts import VerificationAttempt
        from agent.runtime.revision import WorkspaceRevision,WorkspaceRevisionReason
        root=Path(__file__).resolve().parents[2]
        baseline=root/'.research-cache/x4493-c2-controls-892e6453b7f9/original/baseline'
        materials=root/'.research-cache/x4a-e9a64ab917/i'
        if not baseline.is_dir() or not materials.is_dir():self.skipTest('Pinned real Xarray source/materials absent')
        task=self.task()
        row=json.loads((root/'.research-cache/benchmark-20-20261119/prepared/manifest.private.json').read_bytes())['evaluator_rows'][task.instance_id]
        with patch('subprocess.run',side_effect=ForbiddenRPC()),patch('subprocess.Popen',side_effect=ForbiddenRPC()),\
                tempfile.TemporaryDirectory() as temporary:
            directory=Path(temporary);generation=directory/'g';shutil.copytree(baseline,generation)
            identity=RunIdentity('xarray-unit-run','xarray-unit-thread',task.instance_id,WorkspaceIdentity.from_root(generation))
            end=time.monotonic()+horizon
            with lease_owner(directory/'o',execution_deadline=end) as lease:
                runner=NativeXarray4493Runner(task,identity,baseline_root=baseline,generation_root=generation,
                    control_root=directory/'c',runtime_root=directory/'r',materials_root=materials,
                    material_manifest=(materials/'manifest.json').read_bytes(),test_patch=row['test_patch'].encode(),
                    lease=lease,owner_root=directory/'o',execution_deadline=end)
                def attempt(phase, *, attempt_ordinal=0, repair_attempt=0, spec_index=0,
                            spec=None, run_id=None, task_id=None):
                    return VerificationAttempt.started(run_id=identity.run_id if run_id is None else run_id,
                        task_id=task.instance_id if task_id is None else task_id,
                        phase=phase,repair_attempt=repair_attempt,spec_index=spec_index,
                        spec=runner.spec if spec is None else spec,attempt_ordinal=attempt_ordinal,
                        workspace_revision=WorkspaceRevision.unknown(WorkspaceRevisionReason.NOT_GIT))
                yield SimpleNamespace(runner=runner,lease=lease,end=end,task=task,identity=identity,
                                      directory=directory,generation=generation,attempt=attempt)

    def prepared_data(self,case,snapshot,policy,**kwargs):
        """Rejection-only seam data: no config/material payload or real admission."""
        from agent.evaluation.native_xarray4493.candidate import PreparedXarray4493Candidate
        from agent.evaluation.native_xarray4493.execution import PreparedXarrayExecution
        directory=Path(kwargs['directory']);directory.mkdir()
        candidate=PreparedXarray4493Candidate(directory,case.runner.baseline_root,case.task,policy,
            snapshot.tree_sha256,'f'*64,'0'*64,'1'*64)
        return PreparedXarrayExecution(candidate,kwargs['execution_deadline'],'e'*64,'2'*64,'3'*64)

    def observed_data(self,prepared,lease,*,fixture_log='rejection-only fixture',**kwargs):
        """A controlled public-observe return for downstream rejection tests only."""
        guest={'phase':'completed','candidate_sha256':prepared.candidate_sha256,
            'environment_sha256':prepared.environment_sha256,'native_log':fixture_log,
            'exit_code':1}
        (prepared.directory/'guest-result.json').write_text(json.dumps(guest),encoding='utf-8')
        return {'status':'OBSERVED','cleanup_complete':True,'creation_unknown':False,'gate_released':True}

    def recorded_log(self):
        path=Path(__file__).resolve().parents[2]/'.research-cache/x4n-c70680dbe6/REPORT.json'
        if not path.is_file():self.skipTest('Pinned log absent; no synthetic execution substituted')
        return json.loads(path.read_bytes())['observed']['native_log']

    def observer_data(self,case,task,identity,**kwargs):
        """Well-formed recorded-score data, used only on final rejection paths."""
        from agent.evaluation.native_result import validate_native_attempt
        from agent.evaluation.native_observer import NativeObserverResult
        from agent.verification.contracts import (REPORT_SCHEMA,VerificationCase,VerificationCaseStatus,
            VerificationCheckStatus,VerificationReport,VerificationResult)
        native=validate_native_attempt(task,identity,expected_identity=kwargs['expected_identity'],
            log=kwargs['log'],exit_code=kwargs['exit_code'],completed=kwargs['completed'],
            cleanup_complete=kwargs['cleanup_complete'])
        self.assertTrue(native.valid,native.issues)
        mapping=tuple((name,f'test_observer::test_case[c{i:04d}]') for i,(name,_) in enumerate(native.parsed.cases))
        report=VerificationReport(case.runner.spec.name,REPORT_SCHEMA,tuple(
            VerificationCase(case.runner.spec.name,target,VerificationCaseStatus.PASS if status=='PASSED'
                             else VerificationCaseStatus.FAIL)
            for (_,target),(_,status) in zip(mapping,native.parsed.cases)))
        result=VerificationResult.create(name=case.runner.spec.name,argv=case.runner.spec.argv,
            cwd=case.runner.spec.cwd,status=VerificationCheckStatus.FAIL,exit_code=1,report=report,
            message='native_receipt='+identity.attempt_id)
        roster=task.fail_to_pass+task.pass_to_pass
        self.assertEqual(native.identity,identity)
        self.assertEqual(identity,kwargs['expected_identity'])
        self.assertEqual(tuple(name for name,_ in native.parsed.cases),roster)
        self.assertEqual(len(mapping),1690)
        self.assertEqual(tuple(name for name,_ in mapping),roster)
        self.assertEqual(len({target for _,target in mapping}),1690)
        self.assertEqual(result.exit_code,kwargs['exit_code'])
        self.assertEqual(result.message,'native_receipt='+identity.attempt_id)
        self.assertEqual(set(report.case_map),{target for _,target in mapping})
        for (_,target),(_,status) in zip(mapping,native.parsed.cases):
            self.assertEqual(report.case_map[target].status.value,'pass' if status=='PASSED' else 'fail')
        return NativeObserverResult(native,result,mapping)

    def assert_stopped_without_receipt(self,case,result):
        from agent.verification.contracts import VerificationCheckStatus
        self.assertEqual(result.status,VerificationCheckStatus.EXECUTION_ERROR)
        self.assertEqual(case.runner.receipts,[]);self.assertEqual(case.runner.native_attempts,[])
        self.assertEqual(case.lease['containers'],[])
        self.assertEqual(case.lease['_deadlines'],(case.end,case.end+15))
        self.assertFalse(case.runner.bind_attempt(case.attempt('baseline')))
        self.assertFalse(case.runner.bind_attempt(case.attempt('post')))
        self.assertFalse(case.runner.bind_attempt(case.attempt('post',repair_attempt=1)))

    def test_same_tick_deadline_bounds_with_synthetic_owner(self):
        from dataclasses import asdict, replace
        from agent.evaluation.native_xarray4493 import profile
        from agent.evaluation.native_xarray4493.container import lease_owner
        from agent.evaluation.native_xarray4493_runner import NativeXarray4493Runner
        from agent.evaluation.repository_observer import tree_fingerprint
        from agent.runtime import RunIdentity, WorkspaceIdentity
        from tests.evaluation.test_native_r6_profiles import _make_package_repo, _synthetic_task_and_logs

        now=900.046
        end=now+1800
        task,test_patch,*_=_synthetic_task_and_logs('xarray4094')
        task=replace(task,instance_id=profile.TASK,base_commit=profile.BASE)
        root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        baseline,generation=root/'baseline',root/'generation'
        _make_package_repo(baseline,'xarray')
        shutil.copytree(baseline,generation)
        identity=RunIdentity('xarray-unit-run','xarray-unit-thread',task.instance_id,WorkspaceIdentity.from_root(generation))
        self.enterContext(patch.multiple(profile,SPEC=profile.sha(profile.encoded(asdict(task))),
            BASELINE=tree_fingerprint(baseline),TEST_PATCH=profile.sha(test_patch),MATERIAL_MANIFEST=profile.sha(b'manifest')))
        self.enterContext(patch('time.monotonic',return_value=now))
        self.enterContext(patch('subprocess.Popen',side_effect=ForbiddenRPC()))
        lease=self.enterContext(lease_owner(root/'owner',execution_deadline=end))
        args=dict(baseline_root=baseline,generation_root=generation,control_root=root/'control',
                  runtime_root=root/'runtime',materials_root=root/'materials',material_manifest=b'manifest',
                  test_patch=test_patch,lease=lease,owner_root=root/'owner')
        invalid='finite_xarray4493_data_deadline_required'
        for deadline,reason in ((None,invalid),(True,invalid),(math.inf,invalid),(math.nan,invalid),
                                (now-1,'xarray4493_data_deadline'),(now,'xarray4493_data_deadline'),
                                (math.nextafter(end,math.inf),'bounded_original_Xarray_deadline_required')):
            with self.subTest(deadline=deadline),self.assertRaisesRegex(ValueError,reason):
                NativeXarray4493Runner(task,identity,execution_deadline=deadline,**args)
        runner=NativeXarray4493Runner(task,identity,execution_deadline=end,**args)
        self.assertTrue(runner.permits(runner.spec,generation))
        self.assertEqual(lease['deadline'],end)

    def test_invalid_original_deadline_refuses_before_paths(self):
        from agent.evaluation.native_xarray4493_runner import NativeXarray4493Runner
        task=self.task()
        with patch('agent.evaluation.native_nontls_lease.ordinary',side_effect=AssertionError('invalid deadline touched path')):
            for end in (None,True,float('nan'),time.monotonic()-1,time.monotonic()+1801):
                with self.subTest(end=end),self.assertRaisesRegex(ValueError,'deadline'):
                    NativeXarray4493Runner(task,None,baseline_root=None,generation_root=None,
                        control_root=None,runtime_root=None,materials_root=None,material_manifest=None,
                        test_patch=None,lease=None,owner_root=None,execution_deadline=end)

    def test_foreign_task_refuses_before_paths_and_rpc(self):
        from agent.evaluation.native_xarray4493_runner import NativeXarray4493Runner
        with patch('subprocess.run',side_effect=AssertionError('foreign task dispatched')):
            with self.assertRaisesRegex(ValueError,'Fixed Xarray spec'):
                NativeXarray4493Runner(object(),None,baseline_root=None,generation_root=None,
                    control_root=None,runtime_root=None,materials_root=None,material_manifest=None,
                    test_patch=None,lease=None,owner_root=None,execution_deadline=None)

    def test_real_baseline_constructor_needs_started_attempt_before_execution(self):
        from agent.verification.contracts import VerificationCheckStatus
        with patch('subprocess.run',side_effect=AssertionError('constructor dispatched RPC')),self.runner_case() as case:
            runner,lease,end=case.runner,case.lease,case.end
            self.assertTrue(runner.permits(runner.spec,case.generation))
            self.assertEqual(runner.spec.timeout_seconds,600)
            self.assertEqual(runner.run(runner.spec).status,VerificationCheckStatus.EXECUTION_ERROR)
            self.assertEqual(runner.receipts,[])
            self.assertEqual(lease['containers'],[])
            self.assertEqual(lease['_deadlines'],(end,end+15))
            self.assertFalse(runner.bind_attempt(object()))
            self.assertFalse(runner.bind_attempt(case.attempt('post')))
            baseline_attempt=case.attempt('baseline')
            self.assertTrue(runner.bind_attempt(baseline_attempt))
            self.assertFalse(runner.bind_attempt(baseline_attempt))
            target=case.generation/'xarray/core/variable.py';target.write_bytes(target.read_bytes()+b'\n# changed before baseline\n')
            with patch('agent.evaluation.native_xarray4493.execution.prepare_execution',side_effect=AssertionError('changed baseline dispatched preparation')):
                self.assertEqual(runner.run(runner.spec).status,VerificationCheckStatus.EXECUTION_ERROR)
            self.assertFalse(runner.bind_attempt(baseline_attempt))
            self.assertFalse(runner.bind_attempt(case.attempt('baseline')))

    def test_prepare_failure_preserves_global_deadline_and_consumes_attempt_without_receipt(self):
        from agent.evaluation.native_xarray4493 import execution
        from agent.verification.contracts import VerificationCheckStatus
        with self.runner_case(horizon=1200) as case:
            runner,lease=case.runner,case.lease
            baseline=case.attempt('baseline');self.assertTrue(runner.bind_attempt(baseline))
            original_journal=(case.directory/'o/lease.json').read_bytes()
            captured={}
            def failed_prepare(*args,**kwargs):
                captured.update(execution_deadline=kwargs.get('execution_deadline'),
                                operation_deadline=kwargs.get('operation_deadline'))
                raise OSError('controlled public preparation failure')
            started=time.monotonic()
            with patch.object(execution,'prepare_execution',side_effect=failed_prepare),\
                    patch('agent.evaluation.native_xarray4493_runner.time.monotonic',return_value=started):
                result=runner.run(runner.spec)
            self.assertEqual(result.status,VerificationCheckStatus.EXECUTION_ERROR)
            self.assertEqual(captured.get('execution_deadline'),case.end)
            self.assertTrue(type(captured.get('operation_deadline')) in (int,float))
            self.assertGreater(captured['operation_deadline'],started)
            self.assertLessEqual(captured['operation_deadline'],started+600)
            self.assertLess(captured['operation_deadline'],case.end)
            self.assertEqual(runner.receipts,[]);self.assertEqual(runner.native_attempts,[])
            self.assertEqual(lease['containers'],[])
            self.assertEqual(lease['_deadlines'],(case.end,case.end+15))
            self.assertEqual((case.directory/'o/lease.json').read_bytes(),original_journal)
            self.assertFalse(runner.bind_attempt(baseline))
            fresh_same_ordinal=case.attempt('baseline')
            self.assertIsNot(fresh_same_ordinal,baseline)
            self.assertEqual(fresh_same_ordinal.attempt_id,baseline.attempt_id)
            self.assertFalse(runner.bind_attempt(fresh_same_ordinal))
            new_baseline=case.attempt('baseline',attempt_ordinal=1)
            self.assertNotEqual(new_baseline.attempt_id,baseline.attempt_id)
            self.assertFalse(runner.bind_attempt(new_baseline))
            self.assertFalse(runner.bind_attempt(case.attempt('post')))
            self.assertFalse(runner.bind_attempt(case.attempt('post',repair_attempt=1)))

    def test_preparation_exhausting_attempt_cannot_start_observe(self):
        from agent.evaluation.native_xarray4493 import execution,container
        with self.runner_case(horizon=1200) as case:
            self.assertTrue(case.runner.bind_attempt(case.attempt('baseline')))
            started=time.monotonic();clock=[started];captured={}
            def late_prepare(*args,**kwargs):
                captured.update(execution_deadline=kwargs['execution_deadline'],operation_deadline=kwargs['operation_deadline'])
                prepared=self.prepared_data(case,*args,**kwargs);clock[0]=started+601;return prepared
            with patch.object(execution,'prepare_execution',side_effect=late_prepare),\
                    patch.object(container,'observe',side_effect=ForbiddenRPC()),\
                    patch('agent.evaluation.native_xarray4493_runner.time.monotonic',side_effect=lambda:clock[0]):
                result=case.runner.run(case.runner.spec)
            self.assertEqual(captured['execution_deadline'],case.end)
            self.assertLessEqual(captured['operation_deadline'],started+600)
            self.assert_stopped_without_receipt(case,result)

    def test_foreign_prepared_refuses_before_observe(self):
        from agent.evaluation.native_xarray4493 import execution,container
        with self.runner_case(horizon=1200) as case:
            self.assertTrue(case.runner.bind_attempt(case.attempt('baseline')))
            with patch.object(execution,'prepare_execution',return_value=object()),\
                    patch.object(container,'observe',side_effect=ForbiddenRPC()):
                result=case.runner.run(case.runner.spec)
            self.assert_stopped_without_receipt(case,result)

    def test_observe_timeout_preserves_global_end_and_bounded_case(self):
        from agent.evaluation.native_xarray4493 import execution,container
        with self.runner_case(horizon=1200) as case:
            self.assertTrue(case.runner.bind_attempt(case.attempt('baseline')))
            captured={}
            def rejected_observe(prepared,lease,**kwargs):
                captured.update(kwargs)
                return {'status':'ERROR','cleanup_complete':True,'creation_unknown':False,'gate_released':False,
                        'error_message':'xarray4493_case_deadline'}
            with patch.object(execution,'prepare_execution',side_effect=lambda *a,**k:self.prepared_data(case,*a,**k)),\
                    patch.object(container,'observe',side_effect=rejected_observe):
                result=case.runner.run(case.runner.spec)
            self.assertEqual(captured['execution_deadline'],case.end)
            self.assertGreater(captured['timeout_seconds'],0)
            self.assertLessEqual(captured['timeout_seconds'],360)
            self.assert_stopped_without_receipt(case,result)

    def test_guest_environment_or_source_mismatch_refuses_before_observer(self):
        from agent.evaluation.native_xarray4493 import execution,container
        for field in ('environment_sha256','candidate_sha256'):
            with self.subTest(field=field),self.runner_case(horizon=1200) as case:
                self.assertTrue(case.runner.bind_attempt(case.attempt('baseline')))
                def wrong_identity(prepared,lease,**kwargs):
                    value=self.observed_data(prepared,lease,**kwargs)
                    path=prepared.directory/'guest-result.json';guest=json.loads(path.read_bytes())
                    guest[field]='0'*64;path.write_text(json.dumps(guest),encoding='utf-8')
                    return value
                with patch.object(execution,'prepare_execution',side_effect=lambda *a,**k:self.prepared_data(case,*a,**k)),\
                        patch.object(container,'observe',side_effect=wrong_identity),\
                        patch('agent.evaluation.native_xarray4493_runner.observe_native_result',side_effect=ForbiddenRPC()):
                    result=case.runner.run(case.runner.spec)
                self.assert_stopped_without_receipt(case,result)

    def test_malformed_observer_result_is_structured_error_without_receipt(self):
        from agent.evaluation.native_xarray4493 import execution,container
        with self.runner_case(horizon=1200) as case:
            self.assertTrue(case.runner.bind_attempt(case.attempt('baseline')))
            with patch.object(execution,'prepare_execution',side_effect=lambda *a,**k:self.prepared_data(case,*a,**k)),\
                    patch.object(container,'observe',side_effect=self.observed_data),\
                    patch('agent.evaluation.native_xarray4493_runner.observe_native_result',return_value=object()):
                result=case.runner.run(case.runner.spec)
            self.assert_stopped_without_receipt(case,result)

    def test_well_formed_observer_finishing_after_attempt_cannot_issue_receipt(self):
        from agent.evaluation.native_xarray4493 import execution,container
        fixture_log=self.recorded_log()
        with self.runner_case(horizon=1200) as case:
            self.assertTrue(case.runner.bind_attempt(case.attempt('baseline')))
            started=time.monotonic();clock=[started];captured={}
            def late_observer(*args,**kwargs):
                captured['timeout_seconds']=kwargs['timeout_seconds']
                value=self.observer_data(case,*args,**kwargs);clock[0]=started+601;return value
            with patch.object(execution,'prepare_execution',side_effect=lambda *a,**k:self.prepared_data(case,*a,**k)),\
                    patch.object(container,'observe',side_effect=lambda *a,**k:self.observed_data(*a,fixture_log=fixture_log,**k)),\
                    patch('agent.evaluation.native_xarray4493_runner.observe_native_result',side_effect=late_observer),\
                    patch('agent.evaluation.native_xarray4493_runner.time.monotonic',side_effect=lambda:clock[0]):
                result=case.runner.run(case.runner.spec)
            self.assertGreater(captured['timeout_seconds'],0);self.assertLessEqual(captured['timeout_seconds'],30)
            self.assert_stopped_without_receipt(case,result)

    def test_final_generation_drift_after_well_formed_observer_cannot_issue_receipt(self):
        from agent.evaluation.native_xarray4493 import execution,container
        fixture_log=self.recorded_log()
        with self.runner_case(horizon=1200) as case:
            self.assertTrue(case.runner.bind_attempt(case.attempt('baseline')))
            def drifted_observer(*args,**kwargs):
                value=self.observer_data(case,*args,**kwargs)
                path=case.generation/'xarray/core/variable.py'
                path.write_bytes(path.read_bytes()+b'\n# changed after observer\n')
                return value
            with patch.object(execution,'prepare_execution',side_effect=lambda *a,**k:self.prepared_data(case,*a,**k)),\
                    patch.object(container,'observe',side_effect=lambda *a,**k:self.observed_data(*a,fixture_log=fixture_log,**k)),\
                    patch('agent.evaluation.native_xarray4493_runner.observe_native_result',side_effect=drifted_observer):
                result=case.runner.run(case.runner.spec)
            self.assert_stopped_without_receipt(case,result)

    def test_foreign_started_fields_do_not_consume_the_valid_baseline_slot(self):
        from dataclasses import replace
        from agent.verification.contracts import VerificationCheckStatus,VerificationResult,VerificationSummary
        with self.runner_case(horizon=1200) as case:
            runner=case.runner;baseline=case.attempt('baseline')
            foreign_spec=replace(runner.spec,argv=('python','-m','pytest','foreign.py'))
            recorded=baseline.with_result(VerificationSummary.from_result(VerificationResult.create(
                name=runner.spec.name,argv=runner.spec.argv,cwd=runner.spec.cwd,
                status=VerificationCheckStatus.EXECUTION_ERROR,exit_code=None)))
            invalid=(object(),case.attempt('post'),case.attempt('baseline',repair_attempt=1),
                case.attempt('baseline',attempt_ordinal=1),case.attempt('baseline',spec_index=1),
                case.attempt('baseline',spec=foreign_spec),case.attempt('baseline',run_id='foreign-run'),
                case.attempt('baseline',task_id='foreign-task'),recorded)
            before=(case.directory/'o/lease.json').read_bytes()
            for index,attempt in enumerate(invalid):
                with self.subTest(invalid=index):self.assertFalse(runner.bind_attempt(attempt))
            self.assertEqual(runner.receipts,[]);self.assertEqual(case.lease['containers'],[])
            self.assertEqual((case.directory/'o/lease.json').read_bytes(),before)
            self.assertTrue(runner.bind_attempt(baseline))

    def test_foreign_spec_workspace_and_run_identity_are_not_permitted(self):
        from dataclasses import replace
        from agent.runtime import RunIdentity
        from agent.evaluation.native_xarray4493 import execution
        with self.runner_case(horizon=1200) as case:
            runner=case.runner;foreign_spec=replace(runner.spec,argv=('python','-m','pytest','foreign.py'))
            self.assertFalse(runner.permits(foreign_spec,case.generation))
            self.assertFalse(runner.permits(runner.spec,case.directory/'foreign-workspace'))
            identity=runner.identity
            try:
                runner.identity=RunIdentity('foreign-run',identity.thread_id,case.task.instance_id,identity.workspace)
                self.assertFalse(runner.permits(runner.spec,case.generation))
            finally:runner.identity=identity
            self.assertTrue(runner.permits(runner.spec,case.generation))
            self.assertTrue(runner.bind_attempt(case.attempt('baseline')))
            with patch.object(execution,'prepare_execution',side_effect=ForbiddenRPC()):
                result=runner.run(foreign_spec)
            self.assertEqual(result.argv,runner.spec.argv)
            self.assert_stopped_without_receipt(case,result)

    def test_changed_runner_code_bytes_refuse_before_preparation(self):
        from agent.evaluation import native_xarray4493_runner as module
        from agent.evaluation.native_xarray4493 import execution
        with self.runner_case(horizon=1200) as case:
            self.assertTrue(case.runner.bind_attempt(case.attempt('baseline')))
            code_path=Path(module.__file__).resolve();read=Path.read_bytes;original=read(code_path)
            def changed_read(path):
                data=read(path)
                return data+b'\n# controlled external code drift\n' if path.resolve()==code_path else data
            with patch.object(Path,'read_bytes',changed_read),\
                    patch.object(execution,'prepare_execution',side_effect=ForbiddenRPC()):
                self.assertFalse(case.runner.permits(case.runner.spec,case.generation))
                result=case.runner.run(case.runner.spec)
            self.assertEqual(read(code_path),original)
            self.assert_stopped_without_receipt(case,result)

    def test_empty_first_observer_mapping_is_rejected_before_receipt_or_phase_advance(self):
        from dataclasses import replace
        from agent.evaluation.native_xarray4493 import execution,container
        fixture_log=self.recorded_log()
        with self.runner_case(horizon=1200) as case:
            self.assertTrue(case.runner.bind_attempt(case.attempt('baseline')))
            def unmapped_observer(*args,**kwargs):
                value=self.observer_data(case,*args,**kwargs)
                self.assertEqual(len(value.native.parsed.cases),1690)
                self.assertEqual(len(value.verification.report.cases),1690)
                return replace(value,case_mapping=())
            with patch.object(execution,'prepare_execution',side_effect=lambda *a,**k:self.prepared_data(case,*a,**k)),\
                    patch.object(container,'observe',side_effect=lambda *a,**k:self.observed_data(*a,fixture_log=fixture_log,**k)),\
                    patch('agent.evaluation.native_xarray4493_runner.observe_native_result',side_effect=unmapped_observer):
                result=case.runner.run(case.runner.spec)
            self.assert_stopped_without_receipt(case,result)

    def test_foreign_native_receipt_identity_cannot_issue_receipt(self):
        from dataclasses import replace
        from agent.evaluation.native_xarray4493 import execution,container
        fixture_log=self.recorded_log()
        with self.runner_case(horizon=1200) as case:
            self.assertTrue(case.runner.bind_attempt(case.attempt('baseline')))
            def foreign_identity(*args,**kwargs):
                value=self.observer_data(case,*args,**kwargs);identity=value.native.identity
                token=('0' if identity.attempt_id[0]!='0' else '1')+identity.attempt_id[1:]
                return replace(value,native=replace(value.native,identity=replace(identity,attempt_id=token)))
            with patch.object(execution,'prepare_execution',side_effect=lambda *a,**k:self.prepared_data(case,*a,**k)),\
                    patch.object(container,'observe',side_effect=lambda *a,**k:self.observed_data(*a,fixture_log=fixture_log,**k)),\
                    patch('agent.evaluation.native_xarray4493_runner.observe_native_result',side_effect=foreign_identity):
                result=case.runner.run(case.runner.spec)
            self.assert_stopped_without_receipt(case,result)

    def test_duplicate_observer_target_cannot_issue_receipt(self):
        from dataclasses import replace
        from agent.evaluation.native_xarray4493 import execution,container
        fixture_log=self.recorded_log()
        with self.runner_case(horizon=1200) as case:
            self.assertTrue(case.runner.bind_attempt(case.attempt('baseline')))
            def duplicate_target(*args,**kwargs):
                value=self.observer_data(case,*args,**kwargs);mapping=list(value.case_mapping)
                mapping[1]=(mapping[1][0],mapping[0][1]);return replace(value,case_mapping=tuple(mapping))
            with patch.object(execution,'prepare_execution',side_effect=lambda *a,**k:self.prepared_data(case,*a,**k)),\
                    patch.object(container,'observe',side_effect=lambda *a,**k:self.observed_data(*a,fixture_log=fixture_log,**k)),\
                    patch('agent.evaluation.native_xarray4493_runner.observe_native_result',side_effect=duplicate_target):
                result=case.runner.run(case.runner.spec)
            self.assert_stopped_without_receipt(case,result)
