"""Independent scope metadata reaches real SDK prompts without private names."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

import httpx
from langchain_core.messages import HumanMessage
from langchain_core.output_parsers import JsonOutputParser
from langchain_deepseek import ChatDeepSeek
from pydantic import SecretStr

from agent.common.entities import ImplementationPlan
from agent.config import ModelSettings
from agent.evaluation.repository_candidate import CandidatePolicy
from agent.evaluation.repository_runtime import build_repository_runtimes,repository_plan_allowed
from agent.workspace import WorkspaceAccessPolicy


class RepositoryScopeTests(unittest.TestCase):
    def sdk(self,root,policy,access=None,*,file_path="src/main.py"):
        sent=[]
        def provider(request):
            sent.append(json.loads(request.content))
            return httpx.Response(200,json={'id':'scope-mock','object':'chat.completion','created':1,
                'model':'deepseek-v4-flash','choices':[{'index':0,'message':{'role':'assistant',
                    'content':json.dumps({'tasks':[{'file_path':file_path,'logical_task':'fix',
                        'atomic_tasks':[{'atomic_task':'Change return value'}]}]})},'finish_reason':'stop'}],
                'usage':{'prompt_tokens':10,'completion_tokens':5,'total_tokens':15}})
        client=httpx.Client(transport=httpx.MockTransport(provider),trust_env=False,follow_redirects=False)
        self.addCleanup(client.close)
        settings=ModelSettings('deepseek','deepseek-v4-flash','https://api.deepseek.com',SecretStr('offline-scope-key'))
        def factory(settings,*,max_output_tokens,request_timeout_seconds,max_retries):
            return ChatDeepSeek(model=settings.model,api_key=settings.api_key,base_url=settings.base_url,
                max_tokens=max_output_tokens,max_retries=max_retries,timeout=request_timeout_seconds,
                extra_body={'thinking':{'type':'disabled'}},http_client=client)
        return build_repository_runtimes(settings,root,model_factory=factory,policy=policy,access_policy=access),sent

    def values(self,tree='src/main.py'):
        return {'research_findings':[HumanMessage('Inspect the public implementation')],
            'codebase_structure':tree,
            'output_format':JsonOutputParser(pydantic_object=ImplementationPlan).get_format_instructions()}

    def test_sdk_receives_independent_editable_and_visible_read_only_scope(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/'src').mkdir();(root/'src/main.py').write_bytes(b'value=1\n')
            policy=CandidatePolicy(editable_prefixes=('src','public'),protected_paths=('private-marker',),
                immutable_paths=('public/vendor','private-marker/hidden','oracle-marker/nope'))
            runtime,sent=self.sdk(root,policy,WorkspaceAccessPolicy(oracle_paths=('oracle-marker',)))
            values=self.values();before=deepcopy(values)
            result=runtime.architect.extract_implementation_plan(values)
            self.assertIsNone(result.error_code,result);self.assertEqual(values,before)
            text='\n'.join(m['content'] for m in sent[0]['messages'])
            self.assertIn('[TRUSTED REPOSITORY SCOPE]',text)
            self.assertIn('"editable_prefixes":["src","public"]',text)
            self.assertIn('"visible_immutable_prefixes":["public/vendor"]',text)
            self.assertIn('Hidden files and test oracles',text)
            self.assertIn('Visible immutable paths and descendants are read-only.',text)
            self.assertNotIn('private-marker',text);self.assertNotIn('oracle-marker',text)
            self.assertLessEqual(len(json.dumps(sent[0],ensure_ascii=False,separators=(',',':')).encode()),16384)
            self.assertIs(repository_plan_allowed(result.value,root,policy,runtime.access_policy),True)

    def test_sdk_names_test_tree_category_only_when_whole_standard_tree_is_protected(self):
        with tempfile.TemporaryDirectory() as directory:
            for protected in (('tests',),('testing',),('tests/unit',),()):
                with self.subTest(protected=protected):
                    runtime,sent=self.sdk(Path(directory),CandidatePolicy(protected_paths=protected))
                    result=runtime.architect.extract_implementation_plan(self.values())
                    self.assertIsNone(result.error_code,result)
                    text='\n'.join(m['content'] for m in sent[0]['messages'])
                    expected=json.dumps({p:p in protected for p in ('tests','testing')},separators=(',',':'))
                    self.assertIn('"test_trees_evaluator_owned":'+expected,text)

    def test_sdk_accepts_fixed_pytest_and_common_six_immutable_configurations_within_512_bytes(self):
        from agent.evaluation.repository_scope import inject_repository_scope,MAX_SCOPE_BYTES
        # Public data copied from the reviewed Pytest9359 profile, never imported
        # from the private research cache and never inferred from a gold patch.
        pytest_policy=CandidatePolicy(protected_paths=('.git','testing','tests','.pytest_cache','__pycache__',
            '.mypy_cache','.ruff_cache','src/pytest.egg-info'),immutable_paths=(
            'src/_pytest/_version.py','pyproject.toml','setup.cfg','tox.ini','pytest.ini','conftest.py'))
        common_policy=CandidatePolicy(protected_paths=('tests','testing'),immutable_paths=(
            'pyproject.toml','setup.cfg','setup.py','tox.ini','pytest.ini','conftest.py'))
        with tempfile.TemporaryDirectory() as directory:
            for policy in (pytest_policy,common_policy):
                with self.subTest(immutable=policy.immutable_paths):
                    runtime,sent=self.sdk(Path(directory),policy)
                    values=self.values('src/main.py\n'*200);before=deepcopy(values)
                    result=runtime.architect.extract_implementation_plan(values)
                    self.assertIsNone(result.error_code,result)
                    self.assertEqual(len(sent),1);self.assertEqual(values,before)
                    header=inject_repository_scope({'codebase_structure':''},policy,runtime.access_policy)['codebase_structure']
                    self.assertLessEqual(len(header.encode('utf-8')),512)
                    self.assertEqual(MAX_SCOPE_BYTES,512)
                    text='\n'.join(m['content'] for m in sent[0]['messages'])
                    self.assertIn(header,text)
                    self.assertIn('"visible_immutable_prefixes":'+json.dumps(list(policy.immutable_paths),separators=(',',':')),text)
                    self.assertIn('"test_trees_evaluator_owned":{"tests":true,"testing":true}',text)
                    self.assertLessEqual(len(json.dumps(sent[0],ensure_ascii=False,separators=(',',':')).encode()),16384)

    def test_xarray_scope_reaches_sdk_with_all_immutable_paths_within_original_limits(self):
        from agent.evaluation.native_xarray4493.candidate import fixed_policy
        from agent.evaluation.repository_scope import inject_repository_scope,MAX_SCOPE_BYTES
        policy=fixed_policy()
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);target=root/'xarray/core/variable.py'
            target.parent.mkdir(parents=True);target.write_bytes(b'value=1\n')
            runtime,sent=self.sdk(root,policy,file_path='xarray/core/variable.py')
            values=self.values('xarray/core/variable.py\n'*100);before=deepcopy(values)
            result=runtime.architect.extract_implementation_plan(values)
            self.assertIsNone(result.error_code,result)
            self.assertEqual(len(sent),1);self.assertEqual(values,before)
            header=inject_repository_scope({'codebase_structure':''},policy,runtime.access_policy)['codebase_structure']
            self.assertEqual(MAX_SCOPE_BYTES,512)
            self.assertLessEqual(len(header.encode()),512)
            text='\n'.join(m['content'] for m in sent[0]['messages'])
            self.assertIn(header,text)
            self.assertIn('"visible_immutable_prefixes":'+json.dumps(list(policy.immutable_paths),separators=(',',':')),text)
            self.assertIn('"editable_prefixes":["xarray"]',text)
            self.assertIn('"test_trees_evaluator_owned":{"tests":true,"testing":true}',text)
            self.assertIn('immutable paths/descendants read-only',text)
            self.assertNotIn('xarray/tests',text)
            self.assertLessEqual(len(json.dumps(sent[0],ensure_ascii=False,separators=(',',':')).encode()),16384)
            self.assertTrue(repository_plan_allowed(result.value,root,policy,runtime.access_policy))

    def test_scope_budget_rejects_oversized_utf8_metadata_before_sdk_dispatch(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime,sent=self.sdk(Path(directory),CandidatePolicy(editable_prefixes=('public/'+'界'*200,)))
            values=self.values();before=deepcopy(values)
            result=runtime.architect.extract_implementation_plan(values)
            self.assertEqual(result.error_code.value,'model_request_rejected');self.assertIsNone(result.value)
            self.assertEqual(result.usage.cost_source,'not_dispatched');self.assertEqual(sent,[])
            self.assertEqual(values,before)

    def test_existing_input_budget_still_rejects_oversized_values_with_valid_small_scope(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime,sent=self.sdk(Path(directory),CandidatePolicy())
            values=self.values();values['extra_context']='x'*9000
            result=runtime.architect.extract_implementation_plan(values)
            self.assertEqual(result.error_code.value,'model_request_rejected');self.assertEqual(sent,[])

    def test_long_tree_keeps_entire_bounded_scope_and_explicit_excerpt(self):
        from agent.evaluation.repository_scope import inject_repository_scope,MAX_SCOPE_BYTES
        with tempfile.TemporaryDirectory() as directory:
            policy=CandidatePolicy(immutable_paths=('vendor',))
            runtime,sent=self.sdk(Path(directory),policy)
            values=self.values('src/long.py\n'*1000);before=deepcopy(values)
            header=inject_repository_scope({'codebase_structure':''},policy,runtime.access_policy)['codebase_structure']
            self.assertLessEqual(len(header.encode()),MAX_SCOPE_BYTES)
            result=runtime.architect.extract_implementation_plan(values)
            self.assertIsNone(result.error_code,result)
            text='\n'.join(m['content'] for m in sent[0]['messages'])
            self.assertIn(header,text);self.assertIn('[UNTRUSTED TREE EXCERPT; INCOMPLETE]',text)
            self.assertEqual(values,before)

    def test_public_injection_does_not_disclose_hidden_editable_or_immutable_names(self):
        from agent.evaluation.repository_scope import inject_repository_scope
        policy=CandidatePolicy(editable_prefixes=('src','private-marker','oracle-marker'),
            protected_paths=('private-marker',),immutable_paths=('vendor','private-marker/v','oracle-marker/v','.env.local'))
        values={'codebase_structure':'public tree','nested':{'unchanged':True}}
        result=inject_repository_scope(values,policy,WorkspaceAccessPolicy(oracle_paths=('oracle-marker',)))
        self.assertIsNot(result,values);self.assertEqual(values['codebase_structure'],'public tree')
        self.assertNotIn('private-marker',result['codebase_structure']);self.assertNotIn('oracle-marker',result['codebase_structure'])
        self.assertNotIn('.env.local',result['codebase_structure'])
        self.assertIn('"editable_prefixes":["src"]',result['codebase_structure'])
        self.assertIn('"visible_immutable_prefixes":["vendor"]',result['codebase_structure'])

    def test_without_structure_no_scope_is_invented_and_input_is_still_copied(self):
        from agent.evaluation.repository_scope import inject_repository_scope
        values={'file_content':'source'}
        result=inject_repository_scope(values,CandidatePolicy(),WorkspaceAccessPolicy())
        self.assertEqual(result,values);self.assertIsNot(result,values)


if __name__=='__main__':unittest.main()
