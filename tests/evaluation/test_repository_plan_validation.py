"""Safe plan diagnostics through the public validator and runtime guard."""
from dataclasses import asdict
from decimal import Decimal
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from langchain_core.messages import AIMessage

from agent.architect.runtime import ArchitectRuntime
from agent.common.entities import AtomicTask, ImplementationPlan, ImplementationTask, PlanStatus
from agent.developer.runtime import DeveloperRuntime
from agent.evaluation.repository_candidate import CandidatePolicy
from agent.evaluation.repository_plan import validate_repository_plan
from agent.evaluation.repository_runtime import build_repository_runtimes, repository_plan_allowed
from agent.runtime.budget import BudgetErrorCode, UsageStatus
from agent.runtime.calls import capture_model_result
from agent.runtime.config import TokenPricing
from agent.workspace import WorkspaceAccessPolicy


def plan(*paths, steps=1, text='edit'):
    return ImplementationPlan(tasks=[ImplementationTask(file_path=path, logical_task='change',
        atomic_tasks=[AtomicTask(atomic_task=text) for _ in range(steps)]) for path in paths])


class RepositoryPlanValidationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        (self.root/'src').mkdir()
        (self.root/'src/a.py').write_bytes(b'value=1\n')
        self.policy = CandidatePolicy(editable_prefixes=('src',))

    def check(self, value, code, index=0, *, policy=None, access=None):
        policy = self.policy if policy is None else policy
        result = validate_repository_plan(value, self.root, policy, access)
        self.assertEqual(asdict(result), {'allowed':code is None, 'reason_code':code,
                                         'task_index':index if code else None})
        self.assertEqual(repository_plan_allowed(value, self.root, policy, access), result.allowed)
        return result

    def test_existing_new_and_shared_canonical_aliases_remain_allowed(self):
        for value in (plan('src/a.py','src/new/b.py',steps=2),
                      plan('./src/a.py'), plan('workspace_repo/src/a.py'),
                      plan('src/a.py',steps=32)):
            self.check(value, None)
        self.check(plan(*(f'src/{i}.py' for i in range(32))),None)

    def test_plan_level_reasons_do_not_invent_a_task_index(self):
        self.check({'tasks':[]},'plan_type',None)
        self.check(ImplementationPlan(status=PlanStatus.NO_CHANGES,tasks=[]),'plan_status',None)
        self.check(plan(),'plan_task_count',None)
        self.check(plan(*(f'src/{i}.py' for i in range(33))),'plan_task_count',None)

    def test_exact_task_index_duplicate_alias_and_prefix_rules(self):
        self.check(plan('src/a.py','workspace_repo/src/a.py'),'duplicate_path',1)
        for path in ('src2/a.py','source/a.py'):
            self.check(plan('src/a.py',path),'edit_scope',1)
        self.check(plan('src/a.py','src/a.py'),'duplicate_path',1)

    def test_absolute_traversal_root_and_control_paths_stay_rejected(self):
        for path in ('../src/a.py','/src/a.py','C:/src/a.py','C:src/a.py','.',
                     'workspace_repo','src/a\x1f.py','src/a\x7f.py'):
            with self.subTest(path=path):self.check(plan(path),'invalid_path')

    def test_hidden_oracle_fixed_protected_and_immutable_paths_stay_rejected(self):
        policy=CandidatePolicy(immutable_paths=('src/fixed',),protected_paths=('src/oracle',))
        for path in ('.git/config','.env.local','src/oracle/test.py'):
            self.check(plan(path),'access_denied',policy=policy)
        for access in (WorkspaceAccessPolicy(hidden_paths=('src/hidden',)),
                       WorkspaceAccessPolicy(oracle_paths=('src/hidden',))):
            self.check(plan('src/hidden/a.py'),'access_denied',policy=policy,access=access)
        self.check(plan('src/oracle/a.py'),'protected_path',policy=policy,access=WorkspaceAccessPolicy())
        for path in ('src/fixed/a.py','src/fixed/new.py'):
            self.check(plan(path),'immutable_path',policy=policy)

    def test_atomic_count_and_whitespace_reasons_preserve_old_limits(self):
        self.check(plan('src/a.py',steps=0),'atomic_task_count')
        self.check(plan('src/a.py',steps=33),'atomic_task_count')
        self.check(plan('src/a.py',text=' \n\t '),'empty_atomic_task')

    def test_directory_binary_encoding_and_size_are_separate_safe_reasons(self):
        self.check(plan('src'),'path_resolution')
        (self.root/'src/binary.py').write_bytes(b'private\0content')
        self.check(plan('src/binary.py'),'binary_file')
        (self.root/'src/encoding.py').write_bytes(b'\xff')
        self.check(plan('src/encoding.py'),'file_encoding')
        self.check(plan('src/a.py'),'file_size_limit',policy=CandidatePolicy(max_changed_bytes=7))
        (self.root/'src/seven.py').write_bytes(b'1234567')
        self.check(plan('src/seven.py'),None,policy=CandidatePolicy(max_changed_bytes=7))

    def test_filesystem_fault_keeps_task_index_without_exception_content(self):
        secret='UNAUTHORIZED_PATH_AND_FILE_CONTENT'
        with patch.object(Path,'read_bytes',side_effect=PermissionError(secret)):
            result=self.check(plan('src/a.py'),'filesystem_error')
        self.assertNotIn(secret,repr(result))
        with patch.object(Path,'read_bytes',return_value=b'x'*9):
            self.check(plan('src/a.py'),'file_size_limit',policy=CandidatePolicy(max_changed_bytes=8))

    def test_later_file_fault_and_encoding_or_value_faults_have_safe_codes(self):
        (self.root/'src/b.py').write_bytes(b'b=1\n')
        original=Path.read_bytes
        def failing_read(path):
            if path.name=='b.py':raise OSError('PRIVATE SECOND FILE')
            return original(path)
        with patch.object(Path,'read_bytes',failing_read):
            self.check(plan('src/a.py','src/b.py'),'filesystem_error',1)
        for error,code in ((UnicodeError('PRIVATE BYTES'),'encoding_error'),
                           (ValueError('PRIVATE VALUE'),'validation_error')):
            with self.subTest(code=code),patch.object(Path,'read_bytes',side_effect=error):
                self.check(plan('src/a.py'),code)

    def test_missing_workspace_is_a_safe_resolution_rejection(self):
        missing=self.root/'missing-root'
        result=validate_repository_plan(plan('src/a.py'),missing,self.policy)
        self.assertEqual((result.allowed,result.reason_code,result.task_index),(False,'path_resolution',0))
        self.assertFalse(repository_plan_allowed(plan('src/a.py'),missing,self.policy))

    def test_hardlinks_remain_unsupported(self):
        try:os.link(self.root/'src/a.py',self.root/'src/alias.py')
        except OSError as error:self.skipTest(type(error).__name__)
        self.check(plan('src/alias.py'),'unsupported_file')

    def test_symlinks_remain_rejected_by_shared_resolver(self):
        try:(self.root/'src/link.py').symlink_to(self.root/'src/a.py')
        except OSError as error:self.skipTest(type(error).__name__)
        self.check(plan('src/link.py'),'path_resolution')

    def test_guard_returns_safe_reason_with_complete_original_usage_and_digest(self):
        marker='DO_NOT_DISCLOSE_PLAN_OR_PRIVATE_PATH'
        value=plan('src/a.py','private/'+marker+'.py')
        raw=AIMessage(content=marker,id='local-plan',usage_metadata={
            'input_tokens':11,'output_tokens':7,'total_tokens':18})
        source=capture_model_result(value,raw,TokenPricing(Decimal('2'),Decimal('3'),'test'))
        call=lambda values:source
        architect=ArchitectRuntime(call,call,call,call,lambda:'repository')
        developer=DeveloperRuntime(lambda:None,lambda:'repository',call,call,call)
        with patch('agent.evaluation.repository_runtime.durable_architect_runtime',return_value=architect), \
             patch('agent.evaluation.repository_runtime.durable_developer_runtime',return_value=developer):
            runtime=build_repository_runtimes(None,self.root,model_factory=lambda *a,**k:None,policy=self.policy)
        result=runtime.architect.extract_implementation_plan({'research_findings':[]})
        self.assertIsNone(result.value)
        self.assertEqual(result.error_code,BudgetErrorCode.MODEL_OUTPUT_INVALID)
        self.assertEqual(result.error,'Repository plan rejected: reason=edit_scope; task_index=1.')
        self.assertNotIn(marker,result.error)
        self.assertNotIn('private',result.error)
        self.assertIs(result.usage,source.usage)
        self.assertEqual(result.usage.status,UsageStatus.KNOWN)
        self.assertEqual((result.usage.input_tokens,result.usage.output_tokens,result.usage.total_tokens,
            result.usage.cost_microusd,result.usage.cost_source),(11,7,18,43,'configured_estimate'))
        self.assertEqual(result.response_digest,source.response_digest)


if __name__=='__main__':unittest.main()
