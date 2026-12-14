"""Real SQLite/RunRecord integration with authored verification data, no native score."""
import json
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import time
from unittest.mock import patch

from langgraph.checkpoint.sqlite import SqliteSaver
from agent.evaluation import native_nontls_lease as ownership
from agent.evaluation.native_nontls_profile import XARRAY4493
from agent.evaluation.native_runner import NativeAdmission
from agent.evaluation.native_xarray4493_runner import NativeXarray4493Runner,runner_identity
from agent.graph import create_workflow_graph,AgentState
from agent.common.entities import ImplementationPlan,ImplementationTask,AtomicTask
from agent.editing import EditResult,EditStatus
from agent.developer.state import DeveloperStatus
from agent.outcome import WorkflowOutcome
from agent.runtime import (RunIdentity,WorkspaceIdentity,StartRequest,AgentCodeRevision,
    AgentRevisionStatus,semantic_config_digest,BudgetErrorCode)
from agent.runtime.checkpointing import checkpoint_serializer
from agent.runtime.durable import start_run,DurableRunStatus
from agent.verification import VerificationSpec,VerificationCheckStatus
from tests.runtime._config_support import RunConfigTestCase
from tests.runtime.test_durable_runtime import structured_result


class XarrayTerminalGraphTests(RunConfigTestCase):
    def check_case(self,*,unknown=False,journal_fault=False,runtime_fault=False,repair=False,identity_fault=False):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t).resolve();spec=VerificationSpec('authored',('pytest','--junitxml=report.xml'),'.',30)
            config=self.make_config(root,verification_specs=(spec,),max_cost_usd=None)
            identity=RunIdentity('seal-run','seal-thread','authored-component',WorkspaceIdentity.from_root(config.workspace_root))
            request=StartRequest(identity,semantic_config_digest(config),AgentCodeRevision('a'*40,AgentRevisionStatus.KNOWN))
            end=time.monotonic()+120;checks=[]
            with ownership.lease_owner(root/'owner',pins=XARRAY4493,execution_deadline=end) as lease:
                # Only the resource-finalization seam is real here. Execution methods
                # are authored fixture data, never target execution or native admission.
                runner=object.__new__(NativeXarray4493Runner)
                runner.lease=lease;runner._owner=lease['owner'];runner.owner_root=root/'owner'
                runner._deadlines=(end,end+15);runner._end=end
                runner._code=runner_identity(execution_deadline=end)
                runner.generation_root=config.workspace_root;runner.spec=spec
                admission=NativeAdmission(runner)
                if unknown:lease['creation_unknown']=True
                def check(self,spec):
                    checks.append(lease['closed'])
                    return structured_result(spec,VerificationCheckStatus.FAIL if repair and len(checks)==2 else VerificationCheckStatus.PASS)
                def architect(state):
                    return ({'runtime_error_code':BudgetErrorCode.MODEL_REQUEST_REJECTED,
                        'runtime_message':'original fixture error'} if runtime_fault else
                        {'implementation_plan':ImplementationPlan(tasks=[ImplementationTask(file_path='fixture.py',
                            logical_task='authored component',atomic_tasks=[AtomicTask(atomic_task='fixture')])])})
                def factory(config,run_id,saver,clock):
                    return create_workflow_graph(architect=architect,
                        developer=lambda state:{'developer_status':DeveloperStatus.COMPLETED,
                            'last_edit_result':EditResult(EditStatus.APPLIED,'fixture.py')},
                        verification_specs=(spec,),verification_runner=runner,
                        workspace_root=config.workspace_root,runtime_root=config.runtime_root,
                        durable_runtime=True,clock=clock,reviewed_inputs=admission).compile(checkpointer=saver)
                saved=ownership.save_lease
                def save(value,*,pins):
                    if journal_fault and 'terminal_seal' in value:raise OSError('authored journal fault')
                    return saved(value,pins=pins)
                with patch.object(NativeXarray4493Runner,'run',check),\
                        patch.object(NativeXarray4493Runner,'permits',return_value=True),\
                        patch.object(NativeXarray4493Runner,'bind_attempt',return_value=True),\
                        patch.object(ownership,'save_lease',side_effect=save):
                    if identity_fault:
                        with patch('agent.evaluation.native_xarray4493_runner.runner_identity',side_effect=OSError('authored identity failure')):
                            result=start_run(config,request,{},graph_factory=factory,clock=lambda:100.0)
                    else:result=start_run(config,request,{},graph_factory=factory,clock=lambda:100.0)
                self.assertIsNotNone(result.state,result.message)
                failed=unknown or journal_fault or runtime_fault or identity_fault
                self.assertEqual(result.state['outcome'],WorkflowOutcome.FAILED if failed else WorkflowOutcome.COMPLETED)
                seal=result.state['native_resource_seal']
                self.assertEqual(seal['status'],'UNKNOWN' if unknown or journal_fault or identity_fault else 'CLEANED')
                if unknown or journal_fault or identity_fault:self.assertFalse(result.state['acceptance'].accepted)
                if identity_fault:
                    self.assertEqual(seal['code'],'source_identity_unverified')
                    self.assertTrue(ownership.xarray4493_owner_is_sealed(lease),'identity failure must still clean owned resources')
                if runtime_fault:
                    self.assertEqual(result.error_code,'model_request_rejected')
                    self.assertEqual(result.state['runtime_message'],'original fixture error')
                    self.assertEqual(checks,[])
                else:
                    self.assertEqual(checks,[False,False,False] if repair else [False,False])
                    self.assertEqual(result.state['repair_attempts'],1 if repair else 0)
                    self.assertEqual(result.status,DurableRunStatus.COMPLETED)
                record=json.loads((config.runtime_root/result.record_ref).read_bytes())
                self.assertEqual(record['workflow_outcome'],'failed' if failed else 'completed')
                with closing(sqlite3.connect(config.runtime_root/'checkpoints.sqlite',check_same_thread=False)) as connection:
                    saver=SqliteSaver(connection,serde=checkpoint_serializer())
                    checkpoint=saver.get_tuple({'configurable':{'thread_id':identity.thread_id}})
                    values=checkpoint.checkpoint['channel_values']
                    self.assertEqual(values['outcome'],result.state['outcome'])
                    self.assertEqual(values['native_resource_seal'],seal)
                self.assertEqual(lease['_deadlines'],(end,end+15))

    def test_success_seals_after_post_and_is_in_sqlite_and_record(self):self.check_case()
    def test_unknown_cleanup_overrides_green_checks_before_end(self):self.check_case(unknown=True)
    def test_persist_failure_overrides_green_checks_before_end(self):self.check_case(journal_fault=True)
    def test_runtime_failure_end_seals_and_retains_original_error(self):self.check_case(runtime_fault=True)
    def test_runtime_failure_end_keeps_error_when_cleanup_also_unknown(self):self.check_case(runtime_fault=True,unknown=True)
    def test_resources_remain_open_through_repair_then_seal(self):self.check_case(repair=True)
    def test_identity_read_failure_still_seals_cleanup_but_cannot_accept(self):self.check_case(identity_fault=True)

    def test_unbounded_or_unknown_checkpoint_proof_is_rejected(self):
        for value in ({'status':'CLEANED'},
                {'profile':'xarray4493','status':'CLEANED','code':'x'*100000}):
            with self.assertRaises(ValueError):AgentState(native_resource_seal=value)

    def test_contradictory_checkpoint_seal_cannot_claim_cleaned_or_hide_failure(self):
        for status,code in (('CLEANED','source_identity_changed'),('UNKNOWN','owner_sealed')):
            with self.assertRaises(ValueError):
                AgentState(native_resource_seal={'profile':'xarray4493','status':status,'code':code})

    def test_admission_workspace_resolution_fault_is_structured_unknown(self):
        runner=object.__new__(NativeXarray4493Runner)
        admission=NativeAdmission(runner)
        with patch('agent.evaluation.native_runner.Path',side_effect=OSError('authored path failure')):
            result=admission.finalize_resources(runner,'.')
        self.assertEqual(result,{'profile':'xarray4493','status':'UNKNOWN','code':'owner_identity_changed'})

    def test_changed_admission_cannot_silently_skip_xarray_seal(self):
        runner=object.__new__(NativeXarray4493Runner)
        admission=NativeAdmission(runner);admission.runner=object()
        self.assertEqual(admission.finalize_resources(runner,'.')['status'],'UNKNOWN')

    def test_existing_non_xarray_admission_keeps_legacy_behavior(self):
        from agent.evaluation.native_pytest_runner import NativePytestRunner
        runner=object.__new__(NativePytestRunner)
        self.assertIsNone(NativeAdmission(runner).finalize_resources(runner,'.'))
