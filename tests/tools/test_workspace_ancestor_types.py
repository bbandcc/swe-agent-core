"""Existing non-directory ancestors must fail before any proposed CREATE write."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agent.common.entities import AtomicTask, ImplementationPlan, ImplementationTask
from agent.editing import EditErrorCode, EditOperation, EditProposal, EditStatus, WorkspaceEditor
from agent.evaluation.repository_candidate import CandidatePolicy
from agent.evaluation.repository_runtime import repository_plan_allowed
from agent.workspace import WorkspacePathErrorCode, WorkspacePathResolver


class WorkspaceAncestorTypeTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        # Windows runners may supply an 8.3 TEMP alias; the public resolver
        # returns the canonical workspace, including long-path expansion.
        self.root = Path(self.directory.name).resolve()
        (self.root/'src').mkdir()
        self.source = self.root/'src/a.py'
        self.original = b'value=1\n'
        self.source.write_bytes(self.original)
        self.resolver = WorkspacePathResolver(self.root)

    def test_missing_file_under_regular_file_ancestor_is_structurally_rejected(self):
        for path in ('src/a.py/child.py','src/a.py/deeper/child.py',
                     'workspace_repo/src/a.py/child.py','./src/a.py/child.py'):
            with self.subTest(path=path):
                result = self.resolver.resolve_file(path,must_exist=False,allow_absolute=False)
                self.assertFalse(result.ok,result)
                self.assertIsNone(result.path)
                self.assertEqual(result.error_code,WorkspacePathErrorCode.EXPECTED_DIRECTORY)
        self.assertEqual(self.source.read_bytes(),self.original)
        self.assertEqual(list((self.root/'src').iterdir()),[self.source])

    def test_existing_non_directory_ancestor_is_rejected_for_both_resolver_kinds(self):
        for must_exist in (False,True):
            for resolve in (self.resolver.resolve_file,self.resolver.resolve_directory):
                with self.subTest(must_exist=must_exist,resolve=resolve.__name__):
                    result=resolve('src/a.py/child',must_exist=must_exist,allow_absolute=False)
                    self.assertFalse(result.ok,result)
                    self.assertEqual(result.error_code,WorkspacePathErrorCode.EXPECTED_DIRECTORY)

    def test_regular_file_leaf_and_existing_or_missing_directory_parents_keep_their_contract(self):
        self.assertTrue(self.resolver.resolve_file('src/a.py',must_exist=False).ok)
        for path in ('src/new.py','src/missing/deeper/new.py'):
            result=self.resolver.resolve_file(path,must_exist=False,allow_absolute=False)
            self.assertTrue(result.ok,result)
            self.assertEqual(result.path,self.root.joinpath(path))
            self.assertFalse(result.path.exists())
        self.assertTrue(self.resolver.resolve_directory('src/missing/deeper',must_exist=False).ok)
        self.assertFalse((self.root/'src/missing').exists())
        missing=self.resolver.resolve_file('src/missing.py',must_exist=True)
        self.assertEqual(missing.error_code,WorkspacePathErrorCode.PATH_NOT_FOUND)

    def test_s1_rejects_file_ancestor_before_transaction_or_write(self):
        editor=WorkspaceEditor(self.root)
        prepared=editor.begin('src/a.py/child.py')
        self.assertIsNone(prepared.transaction)
        self.assertEqual(prepared.edit_result.status,EditStatus.REJECTED)
        self.assertEqual(prepared.edit_result.error_code,EditErrorCode.PATH_INVALID)
        result=editor.apply(EditProposal(task_id='ancestor.step1',path='src/a.py/child.py',
            operation=EditOperation.CREATE,new_text='value=2\n'))
        self.assertEqual(result.status,EditStatus.REJECTED)
        self.assertEqual(result.error_code,EditErrorCode.PATH_INVALID)
        self.assertEqual(self.source.read_bytes(),self.original)

    def test_s1_can_still_create_under_existing_and_new_parents(self):
        editor=WorkspaceEditor(self.root)
        for index,path in enumerate(('src/added.py','src/new/deeper/added.py')):
            result=editor.apply(EditProposal(task_id=f'create.step{index}',path=path,
                operation=EditOperation.CREATE,new_text='created=1\n'))
            self.assertEqual(result.status,EditStatus.APPLIED,result)
            self.assertEqual(self.root.joinpath(path).read_bytes(),b'created=1\n')

    def test_plan_uses_the_shared_rejection_without_its_own_ancestor_rule(self):
        value=ImplementationPlan(tasks=[ImplementationTask(file_path='src/a.py/child.py',
            logical_task='create',atomic_tasks=[AtomicTask(atomic_task='write child')])])
        self.assertFalse(repository_plan_allowed(value,self.root,CandidatePolicy()))

    def test_ancestor_metadata_failure_is_a_safe_structured_rejection(self):
        original=Path.lstat
        def inaccessible(path,*args,**kwargs):
            if path==self.root/'src':raise PermissionError('PRIVATE ERROR DETAIL')
            return original(path,*args,**kwargs)
        with patch.object(Path,'is_symlink',return_value=False), \
             patch.object(Path,'is_junction',return_value=False,create=True), \
             patch.object(Path,'lstat',inaccessible):
            result=self.resolver.resolve_file('src/new.py',must_exist=False,allow_absolute=False)
        self.assertFalse(result.ok,result)
        self.assertEqual(result.error_code,WorkspacePathErrorCode.PATH_INVALID)
        self.assertNotIn('PRIVATE ERROR DETAIL',result.message)
        self.assertFalse((self.root/'src/new.py').exists())

    def test_escape_absolute_and_link_rules_stay_closed(self):
        for path in ('../escape.py',str(self.root/'absolute.py'),'C:/escape.py'):
            with self.subTest(path=path):
                result=self.resolver.resolve_file(path,must_exist=False,allow_absolute=False)
                self.assertEqual(result.error_code,WorkspacePathErrorCode.PATH_INVALID)
        link=self.root/'src/link'
        try:link.symlink_to(self.root/'src',target_is_directory=True)
        except OSError as error:self.skipTest(type(error).__name__)
        result=self.resolver.resolve_file('src/link/new.py',must_exist=False,allow_absolute=False)
        self.assertEqual(result.error_code,WorkspacePathErrorCode.PATH_INVALID)


if __name__=='__main__':unittest.main()
