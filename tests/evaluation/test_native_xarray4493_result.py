"""Public result boundary; recorded author evidence is a fixture, not a new run."""
import time
import unittest
import copy
import json
from pathlib import Path
import shutil
import tempfile


class XarrayResultTests(unittest.TestCase):
    def test_expired_result_refuses_without_reading_materials(self):
        from agent.evaluation.native_xarray4493.result import validate_guest
        with self.assertRaisesRegex(ValueError, 'deadline'):
            validate_guest(None, {}, execution_deadline=time.monotonic()-1)

    def test_phase_summary_distinguishes_failure_skip_and_xpass(self):
        from agent.evaluation.native_xarray4493.cases import summarize
        nodes=['xarray/tests/test_dask.py::test_'+s for s in ('fail','skip','xpass')]
        reports=[]
        for node in nodes:
            reports.extend([[node,'setup','passed',None,None],
                            [node,'teardown','passed',None,None]])
        reports.extend([[nodes[0],'call','failed',None,None],
                        [nodes[1],'call','skipped',None,['file.py',4,'Skipped: absent']],
                        [nodes[2],'call','passed','known reason',None]])
        value=summarize(nodes,reports)
        self.assertEqual(list(value['cases'].values()),['FAILED','SKIPPED','XPASS'])
        with self.assertRaisesRegex(ValueError,'incomplete'):
            summarize(nodes,reports[:-1])


class XarrayRecordedResultTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from agent.evaluation.native_xarray4493.candidate import PreparedXarray4493Candidate,fixed_policy
        from agent.evaluation.native_xarray4493.execution import PreparedXarrayExecution
        from agent.evaluation.native_xarray4493.profile import sha
        from agent.evaluation.native_xarray4493.runtime import ABI_CHECKS,VERSIONS
        from agent.evaluation.native_task_spec import prepare_native_task
        root=Path(__file__).resolve().parents[2]
        report=root/'.research-cache/x4n-c70680dbe6/REPORT.json'
        cls.materials=root/'.research-cache/x4a-e9a64ab917/i'
        taskfile=root/'.research-cache/benchmark-20-20261119/prepared/manifest.private.json'
        if not report.is_file() or not taskfile.is_file() or not cls.materials.is_dir():
            raise unittest.SkipTest('Pinned author evidence absent; no synthetic native run substituted')
        cls.temp=tempfile.TemporaryDirectory();cls.addClassCleanup(cls.temp.cleanup)
        directory=Path(cls.temp.name)
        (directory/'materials').mkdir();(directory/'execution-inputs/candidate').mkdir(parents=True)
        shutil.copyfile(cls.materials/'manifest.json',directory/'materials/manifest.json')
        row=json.loads(taskfile.read_bytes())['evaluator_rows']['pydata__xarray-4493']
        task=prepare_native_task(row,expected_row_sha256='955abd4a030be374c2d7232b96889a53aa5d06e6239d852fd3f7c123ec252fa1')
        c1=PreparedXarray4493Candidate(directory,directory,task,fixed_policy(),'c'*64,'e'*64,'i'*64,'h'*64)
        cls.prepared=PreparedXarrayExecution(c1,time.monotonic()+600,'e'*64,'i'*64,'h'*64)
        original=json.loads(report.read_bytes())['observed']
        obs=copy.deepcopy(original['observation']);origins={}
        # Adapt old path-only author evidence to the new structured schema.
        # This unit fixture is never a prepared execution or container receipt.
        from agent.evaluation.native_xarray4493.result import PATCHED_TESTS
        for name,path in obs['origins'].items():
            if path.startswith('/materials/'):
                relative=path.removeprefix('/materials/');source=cls.materials/relative
                destination=directory/'materials'/relative;destination.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(source,destination);value=sha(source.read_bytes())
            else:
                relative=path.removeprefix('/work/candidate/');source=cls.materials/'source'/relative
                value=PATCHED_TESTS.get(relative,sha(source.read_bytes()))
            origins[name]={'path':path,'sha256':value}
        for name in ('distributed','tornado','bokeh'):
            relative='deps/'+name+'/__init__.py';source=cls.materials/relative
            destination=directory/'materials'/relative;destination.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(source,destination)
            origins[name]={'path':'/materials/'+relative,'sha256':sha(source.read_bytes())}
        for name in ('numpy','scipy','pytest','_pytest'):
            origins[name]={'path':'/opt/miniconda3/envs/testbed/lib/python3.10/site-packages/'+name+'/__init__.py','sha256':'0'*64}
        obs.update(origins=origins,origins_before=copy.deepcopy(origins),versions=VERSIONS.copy(),numpy_abi=16777225,
                   abi_checks={name:True for name in ABI_CHECKS},startup={'isolated':True,'no_site':True})
        cls.guest={'phase':'completed','candidate_import_verified':True,'cleanup_children':True,
            'source_unchanged':True,'remaining_namespace_pids':[],'candidate_sha256':'c'*64,
            'environment_sha256':'e'*64,'exit_code':obs['exit_code'],'native_log':original['native_log'],
            'native_stderr':original['native_stderr'],'startup':{'isolated':True,'no_site':True},'observation':obs}

    def validate(self,value):
        from agent.evaluation.native_xarray4493.result import validate_guest
        return validate_guest(self.prepared,value,execution_deadline=time.monotonic()+30)

    def test_complete_recorded_failure_is_valid_evidence_not_a_passing_result(self):
        self.assertEqual(self.guest['exit_code'],1)
        self.assertIsNone(self.validate(copy.deepcopy(self.guest)))

    def test_roster_phase_log_and_dependency_drift_are_rejected(self):
        for change in ('roster','phase','log','dask','abi','startup','cleanup'):
            with self.subTest(change=change):
                guest=copy.deepcopy(self.guest);obs=guest['observation']
                if change=='roster':obs['ids'].pop()
                elif change=='phase':obs['reports'].pop()
                elif change=='log':guest['native_log']=''
                elif change=='dask':obs['origins']['dask']['path']='/image/dask/__init__.py'
                elif change=='abi':obs['abi_checks']['dask-synchronous']=False
                elif change=='startup':guest['startup']['isolated']=False
                elif change=='cleanup':guest['remaining_namespace_pids']=[7]
                with self.assertRaises(ValueError):self.validate(guest)

    def test_complete_required_p2p_failure_is_valid_data_and_remains_a_regression(self):
        from agent.evaluation.native_result import NativeAttemptIdentity,validate_native_attempt
        from agent.evaluation.native_xarray4493.profile import IMAGE
        from agent.verification.contracts import (REPORT_SCHEMA,VerificationCase,VerificationCaseStatus,
            VerificationCheckStatus,VerificationReport,VerificationResult,VerificationStatus)
        from agent.verification.evaluation import classify_verification,evaluate_acceptance
        guest=copy.deepcopy(self.guest);node=self.prepared.task.pass_to_pass[0]
        next(row for row in guest['observation']['reports'] if row[:2]==[node,'call'])[2]='failed'
        self.assertIn('PASSED '+node,guest['native_log'].split('\n'))
        guest['native_log']='\n'.join('FAILED '+node+' - controlled required regression' if line=='PASSED '+node
                                      else line for line in guest['native_log'].split('\n'))
        self.assertIsNone(self.validate(guest))
        native=[];verification=[]
        for phase,value,token in (('baseline',self.guest,'a'),('post',guest,'b')):
            identity=NativeAttemptIdentity(self.prepared.task.instance_id,self.prepared.task.row_sha256,
                IMAGE,self.prepared.environment_sha256,self.prepared.candidate_sha256,token*32,phase,0)
            result=validate_native_attempt(self.prepared.task,identity,expected_identity=identity,
                log=value['native_log'],exit_code=value['exit_code'],completed=True,cleanup_complete=True)
            self.assertTrue(result.valid,result.issues);native.append(result)
            report=VerificationReport('native-observer',REPORT_SCHEMA,tuple(
                VerificationCase('native-observer',name,VerificationCaseStatus.PASS if status=='PASSED'
                                 else VerificationCaseStatus.FAIL) for name,status in result.parsed.cases))
            verification.append(VerificationResult.create(name='native-observer',
                argv=('python','-m','pytest','--junitxml=report.xml'),cwd='.',
                status=VerificationCheckStatus.FAIL,exit_code=1,report=report))
        self.assertEqual(len(native[1].parsed.cases),1690)
        self.assertEqual(dict(native[1].parsed.cases)[node],'FAILED')
        self.assertFalse(native[1].parsed.strict_passed)
        self.assertEqual(classify_verification(verification[:1],verification[1:]),VerificationStatus.REGRESSION)
        self.assertFalse(evaluate_acceptance(verification[:1],verification[1:]).accepted)

    def test_errors_in_required_or_unscored_binary_cases_are_rejected(self):
        from agent.evaluation.native_xarray4493.cases import summarize
        cases=summarize(self.guest['observation']['ids'],self.guest['observation']['reports'])['cases']
        required=set(self.prepared.task.fail_to_pass+self.prepared.task.pass_to_pass)
        extra=next(node for node,status in cases.items() if status=='PASSED' and node not in required)
        for node in (self.prepared.task.fail_to_pass[0],self.prepared.task.pass_to_pass[0],extra):
            with self.subTest(node=node):
                guest=copy.deepcopy(self.guest)
                next(row for row in guest['observation']['reports'] if row[:2]==[node,'teardown'])[2]='failed'
                guest['native_log']='\n'.join('ERROR '+node+' - controlled teardown error'
                    if line=='PASSED '+node or line.startswith('FAILED '+node+' - ') else line
                    for line in guest['native_log'].split('\n'))
                with self.assertRaisesRegex(ValueError,'xarray_case_outcomes'):self.validate(guest)

    def test_failure_in_one_of_47_unscored_binary_cases_is_rejected(self):
        from agent.evaluation.native_xarray4493.cases import summarize
        cases=summarize(self.guest['observation']['ids'],self.guest['observation']['reports'])['cases']
        required=set(self.prepared.task.fail_to_pass+self.prepared.task.pass_to_pass)
        extra=[node for node,status in cases.items() if status=='PASSED' and node not in required]
        self.assertEqual(len(extra),47)
        node=extra[0];guest=copy.deepcopy(self.guest)
        next(row for row in guest['observation']['reports'] if row[:2]==[node,'call'])[2]='failed'
        self.assertIn('PASSED '+node,guest['native_log'].split('\n'))
        guest['native_log']='\n'.join('FAILED '+node+' - controlled unscored failure' if line=='PASSED '+node
                                      else line for line in guest['native_log'].split('\n'))
        with self.assertRaisesRegex(ValueError,'xarray_case_outcomes'):self.validate(guest)

    def test_all_required_cases_pass_with_exit_one_is_rejected(self):
        from agent.evaluation.native_log import parse_native_log
        guest=copy.deepcopy(self.guest);node=self.prepared.task.fail_to_pass[0]
        next(row for row in guest['observation']['reports'] if row[:2]==[node,'call'])[2]='passed'
        guest['native_log']='\n'.join('PASSED '+node if line.startswith('FAILED '+node+' - ') else line
                                      for line in guest['native_log'].split('\n'))
        required=self.prepared.task.fail_to_pass+self.prepared.task.pass_to_pass
        parsed=parse_native_log('pytest',guest['native_log'],required)
        self.assertTrue(parsed.strict_passed)
        self.assertEqual(guest['exit_code'],1)
        self.assertEqual(guest['observation']['exit_code'],1)
        with self.assertRaisesRegex(ValueError,'xarray_case_outcomes'):self.validate(guest)

    def test_execution_deadline_cannot_be_extended(self):
        from agent.evaluation.native_xarray4493.result import validate_guest
        with self.assertRaisesRegex(ValueError,'not_extensible'):
            validate_guest(self.prepared,self.guest,execution_deadline=self.prepared.execution_deadline+1)

    def test_complete_f2p_pass_is_also_valid_evidence(self):
        guest=copy.deepcopy(self.guest);node=self.prepared.task.fail_to_pass[0]
        next(row for row in guest['observation']['reports'] if row[:2]==[node,'call'])[2]='passed'
        guest['exit_code']=guest['observation']['exit_code']=0
        guest['native_log']='\n'.join('PASSED '+node if line.startswith('FAILED '+node+' - ') else line
                                      for line in guest['native_log'].split('\n'))
        self.assertIsNone(self.validate(guest))

    def test_integer_startup_flag_is_not_isolation_evidence(self):
        guest=copy.deepcopy(self.guest);guest['startup']['isolated']=1
        with self.assertRaises(ValueError):self.validate(guest)


class XarrayLinuxRecordedOriginTests(unittest.TestCase):
    """Replay real e891 guest bytes at the result seam, never as a fresh run."""

    @classmethod
    def setUpClass(cls):
        from agent.evaluation.native_xarray4493.candidate import PreparedXarray4493Candidate,fixed_policy
        from agent.evaluation.native_xarray4493.execution import PreparedXarrayExecution
        from agent.evaluation.native_task_spec import prepare_native_task
        root=Path(__file__).resolve().parents[2]
        directory=root/'.research-cache/x4493-c2-controls-e7e798ec1449/original/prepared'
        taskfile=root/'.research-cache/benchmark-20-20261119/prepared/manifest.private.json'
        if not (directory/'guest-result.json').is_file() or not taskfile.is_file():
            raise unittest.SkipTest('Real Linux e891 observation absent; synthetic origins forbidden')
        cls.guest=json.loads((directory/'guest-result.json').read_bytes())
        config=json.loads((directory/'execution-inputs/config.json').read_bytes())
        row=json.loads(taskfile.read_bytes())['evaluator_rows']['pydata__xarray-4493']
        task=prepare_native_task(row,expected_row_sha256='955abd4a030be374c2d7232b96889a53aa5d06e6239d852fd3f7c123ec252fa1')
        c1=PreparedXarray4493Candidate(directory,directory,task,fixed_policy(),config['candidate_sha256'],
            config['candidate_environment_sha256'],'recorded-fixture','recorded-fixture')
        # The result-only fixture has a current inspection horizon. It cannot
        # pass production prepare/lease checks or replay the consumed execution.
        cls.prepared=PreparedXarrayExecution(c1,time.monotonic()+300,config['environment_sha256'],
            'recorded-fixture','recorded-fixture')

    def validate(self,guest):
        from agent.evaluation.native_xarray4493.result import validate_guest
        return validate_guest(self.prepared,guest,execution_deadline=time.monotonic()+30)

    def test_actual_linux_guest_has_valid_post_patch_origin_bytes(self):
        self.assertIsNone(self.validate(copy.deepcopy(self.guest)))

    def test_crlf_and_wrong_hashes_refuse_for_every_patched_test_module(self):
        crlf={
            'xarray.tests.test_dask':'d43123c10cd1e3255a26da134b271c55ac0463a66d7b6d5170a81930fd544ca1',
            'xarray.tests.test_dataset':'b7a1bc2b60815f9cc7cbe5200e340c0bd03c30a7ac85477b5172dff2450cae31',
            'xarray.tests.test_interp':'8c2b6cd2730956dca01f97692aec363ebd9c7cb7885832c1c6d31b299157d471',
            'xarray.tests.test_variable':'0517168546a11dc2b0b3ed077f58d7cbe7ced8f5b53ca2aea93cd0c6877c647e'}
        for module,digest in crlf.items():
            for wrong in (digest,'0'*64):
                with self.subTest(module=module,digest=wrong):
                    guest=copy.deepcopy(self.guest)
                    guest['observation']['origins'][module]['sha256']=wrong
                    with self.assertRaisesRegex(ValueError,'xarray_origin_bytes'):self.validate(guest)

    def test_fixed_baseline_and_test_patch_bytes_are_unchanged(self):
        from agent.evaluation.native_xarray4493.cases import FILES
        from agent.evaluation.native_xarray4493.profile import sha,TEST_PATCH
        manifest=json.loads((self.prepared.materials/'manifest.json').read_bytes())
        before={name:(self.prepared.materials/'source'/name).read_bytes() for name in FILES}
        patch=(self.prepared.inputs/'test.patch').read_bytes()
        self.assertEqual(sha(patch),TEST_PATCH)
        self.assertTrue(all(sha(value)==manifest['source'][name] for name,value in before.items()))
        self.validate(copy.deepcopy(self.guest))
        self.assertTrue(all((self.prepared.materials/'source'/name).read_bytes()==value for name,value in before.items()))
        self.assertEqual((self.prepared.inputs/'test.patch').read_bytes(),patch)

    def test_full_observation_and_scored_roster_remain_distinct(self):
        from collections import Counter
        from agent.evaluation.native_xarray4493.cases import summarize
        observation=self.guest['observation'];value=summarize(observation['ids'],observation['reports'])
        self.assertEqual(len(observation['ids']),1853)
        self.assertEqual(dict(Counter(value['cases'].values())),
                         {'PASSED':1736,'FAILED':1,'SKIPPED':17,'XFAIL':74,'XPASS':25})
        self.assertEqual(len(self.prepared.task.pass_to_pass),1689)
        self.assertEqual(len(self.prepared.task.fail_to_pass),1)
        self.assertTrue(all(value['cases'][node]=='PASSED' for node in self.prepared.task.pass_to_pass))
        self.assertEqual(value['cases'][self.prepared.task.fail_to_pass[0]],'FAILED')
