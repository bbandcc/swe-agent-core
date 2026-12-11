"""Original native monotonic horizon survives the durable epoch handoff."""
import unittest

from agent.evaluation.native_deadline import bind_native_deadline


class NativeDeadlineTests(unittest.TestCase):
    def test_real_start_run_persists_original_deadline_after_delayed_handoff(self):
        from contextlib import closing
        from pathlib import Path
        import sqlite3
        import tempfile
        from langgraph.checkpoint.sqlite import SqliteSaver
        from langgraph.graph import StateGraph,START,END
        from agent.config import ModelSettings
        from agent.outcome import WorkflowOutcome
        from agent.runtime import (RunConfig,RunIdentity,WorkspaceIdentity,StartRequest,
            AgentCodeRevision,AgentRevisionStatus,semantic_config_digest)
        from agent.runtime.boundary import DurableBudgetBoundary,DurableBudgetState
        from agent.runtime.budget import BudgetErrorCode
        from agent.runtime.checkpointing import checkpoint_serializer
        from agent.runtime.durable import start_run,DurableRunStatus
        class State(DurableBudgetState):
            run_identity:RunIdentity|None=None
            run_config_digest:str|None=None
            agent_revision:AgentCodeRevision|None=None
            outcome:WorkflowOutcome=WorkflowOutcome.PENDING
        now=[100.0];seen={}
        bridge=bind_native_deadline(130.0,monotonic=lambda:now[0],wall_time=lambda:1000.0)
        now[0]=110.0
        def factory(config,run_id,saver,clock):
            boundary=DurableBudgetBoundary(run_id,clock=clock,
                model_request_timeout_seconds=config.model_request_timeout_seconds)
            def node(state):
                seen['deadline']=state.budget.deadline_at
                seen['remaining']=state.budget.deadline_at-clock()
                seen['model_timeout'],seen['update']=boundary.model_dispatch_timeout(state)
                now[0]=130.0
                return {**boundary.check_deadline(state),'outcome':WorkflowOutcome.FAILED}
            graph=StateGraph(State);graph.add_node('deadline',node)
            graph.add_edge(START,'deadline');graph.add_edge('deadline',END)
            return graph.compile(checkpointer=saver)
        with tempfile.TemporaryDirectory(prefix='native-deadline-test-') as temporary:
            root=Path(temporary);workspace=root/'w';workspace.mkdir()
            config=RunConfig(workspace,root/'r',ModelSettings('deepseek','deepseek-v4-flash',
                'https://api.deepseek.com',None),64,(),timeout_seconds=bridge.timeout_seconds,
                max_steps=4,model_request_timeout_seconds=7)
            identity=RunIdentity('deadline-run','deadline-thread','deadline-task',WorkspaceIdentity.from_root(workspace))
            request=StartRequest(identity,semantic_config_digest(config),AgentCodeRevision('a'*40,AgentRevisionStatus.KNOWN))
            result=start_run(config,request,{},graph_factory=factory,clock=bridge.clock)
            self.assertEqual(result.status,DurableRunStatus.FAILED)
            self.assertEqual(result.error_code,BudgetErrorCode.TIMEOUT_OVERRUN.value)
            self.assertFalse(result.audit_incomplete)
            self.assertEqual(seen,{'deadline':1030.0,'remaining':20.0,'model_timeout':7.0,'update':{}})
            self.assertEqual(result.state['run_config_digest'],semantic_config_digest(config))
            uri='file:'+(config.runtime_root/'checkpoints.sqlite').as_posix()+'?mode=ro'
            with closing(sqlite3.connect(uri,uri=True,check_same_thread=False)) as connection:
                saver=SqliteSaver(connection,serde=checkpoint_serializer())
                saved=saver.get_tuple({'configurable':{'thread_id':identity.thread_id,'checkpoint_ns':''}})
                self.assertEqual(saved.checkpoint['channel_values']['budget'].deadline_at,1030.0)

    def test_clock_rejects_invalid_or_regressing_monotonic_and_stays_unusable(self):
        for invalid in (True,0,-1,float('nan'),float('inf'),'110',109.0):
            now=[100.0]
            bridge=bind_native_deadline(130.0,monotonic=lambda:now[0],wall_time=lambda:1000.0)
            self.assertEqual(bridge.clock(),1000.0)
            now[0]=110.0;self.assertEqual(bridge.clock(),1010.0)
            now[0]=invalid
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):bridge.clock()
            now[0]=111.0
            with self.assertRaises(ValueError):bridge.clock()

    def test_first_clock_read_after_original_end_refuses(self):
        for late in (130.0,131.0):
            now=[100.0]
            bridge=bind_native_deadline(130.0,monotonic=lambda:now[0],wall_time=lambda:1000.0)
            now[0]=late
            with self.subTest(late=late),self.assertRaises(ValueError):bridge.clock()

    def test_invalid_original_horizon_or_clock_anchors_refuse(self):
        for invalid in (None,True,0,-1,float('nan'),float('inf'),'130'):
            for field in ('execution','monotonic','wall'):
                values={'execution':130.0,'monotonic':100.0,'wall':1000.0};values[field]=invalid
                with self.subTest(field=field,value=invalid),self.assertRaises(ValueError):
                    bind_native_deadline(values['execution'],monotonic=lambda:values['monotonic'],
                                         wall_time=lambda:values['wall'])
        for end in (99.0,100.0,1900.0001):
            with self.subTest(end=end),self.assertRaises(ValueError):
                bind_native_deadline(end,monotonic=lambda:100.0,wall_time=lambda:1000.0)
        bridge=bind_native_deadline(1900.0,monotonic=lambda:100.0,wall_time=lambda:1000.0)
        self.assertEqual(bridge.timeout_seconds,1800.0)

    def test_delayed_handoff_spends_time_at_the_public_budget_boundary(self):
        from agent.runtime.boundary import DurableBudgetBoundary,DurableBudgetState
        from agent.runtime.budget import BudgetErrorCode,BudgetSnapshot
        monotonic=[100.0]
        bridge=bind_native_deadline(130.0,monotonic=lambda:monotonic[0],wall_time=lambda:1000.0)
        self.assertEqual(bridge.execution_deadline,130.0)
        self.assertEqual(bridge.timeout_seconds,30.0)
        self.assertEqual(bridge.deadline_at,1030.0)
        monotonic[0]=110.0
        self.assertEqual(bridge.clock(),1000.0)
        state=DurableBudgetState(budget=BudgetSnapshot.create(max_steps=4,max_cost_usd=None,deadline_at=bridge.deadline_at))
        boundary=DurableBudgetBoundary('deadline-test',clock=bridge.clock)
        timeout,update=boundary.model_dispatch_timeout(state)
        self.assertEqual(timeout,20.0)
        self.assertEqual(update,{})
        monotonic[0]=130.0
        self.assertEqual(boundary.check_deadline(state)['runtime_error_code'],BudgetErrorCode.TIMEOUT_OVERRUN)


if __name__=='__main__':unittest.main(verbosity=2)
