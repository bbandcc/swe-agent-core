"""Offline 20/20 closure, generic candidate prep, production graph, SQLite, and recovery tests for R6.3."""
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from langgraph.checkpoint.sqlite import SqliteSaver

from agent.common.entities import AtomicTask, ImplementationPlan, ImplementationTask
from agent.developer.state import DeveloperStatus
from agent.editing import EditResult, EditStatus
from agent.evaluation import native_nontls_container, native_nontls_lease as ownership
from agent.evaluation.native_django_baseline import (
    DJANGO15252_ROW_SHA256,
    DJANGO15252_TASK_ID,
    MIGRATION_LABEL,
    SCHEMA_CASE,
)
from agent.evaluation.native_generic_candidate import (
    PreparedGenericCandidate,
    prepare_generic_candidate,
    validate_candidate_inputs,
    validate_guest,
    validate_status,
)
from agent.evaluation.native_generic_runner import (
    GenericNoTlsNativeRunner,
    REVIEWED_RUNNER_PROFILES,
    REVIEWED_TASK_PROFILES,
    reviewed_runner_profile_for_task,
)
from agent.evaluation.native_nontls_profile import (
    CANONICAL_NOTLS_PROFILES,
    SEALABLE_NOTLS_PROFILES,
)
from agent.evaluation.native_runner import NativeAdmission, REVIEWED_NATIVE_SEAL_PROFILES
from agent.evaluation.native_task_spec import NativeEnvironmentRequirements, NativeTaskSpec
from agent.evaluation.repository_candidate import freeze_candidate
from agent.evaluation.repository_observer import tree_fingerprint
from agent.graph import AgentState, create_workflow_graph
from agent.outcome import WorkflowOutcome
from agent.runtime import (
    AgentCodeRevision,
    AgentRevisionStatus,
    RunIdentity,
    StartRequest,
    WorkspaceIdentity,
    semantic_config_digest,
)
from agent.runtime.checkpointing import checkpoint_serializer
from agent.runtime.durable import DurableRunStatus, start_run
from agent.verification import VerificationCheckStatus
from tests.evaluation.test_native_django_baseline import (
    _django15252_baseline_log,
    _django15252_gold_log,
    _django15252_spec,
)
from tests.runtime._config_support import RunConfigTestCase


ALL_TWENTY_TASKS = frozenset({
    'psf__requests-3362',
    'pallets__flask-4045',
    'pallets__flask-5063',
    'pytest-dev__pytest-9359',
    'mwaskom__seaborn-3010',
    'sympy__sympy-14308',
    'pydata__xarray-4493',
    'scikit-learn__scikit-learn-13496',
    'scikit-learn__scikit-learn-13142',
    'pydata__xarray-4094',
    'sphinx-doc__sphinx-7975',
    'sphinx-doc__sphinx-8435',
    'pylint-dev__pylint-7228',
    'astropy__astropy-6938',
    'astropy__astropy-14995',
    'matplotlib__matplotlib-23913',
    'matplotlib__matplotlib-25079',
    'django__django-13768',
    'django__django-15252',
    'sympy__sympy-18835',
})

R63_PROFILE_KEYS = (
    'sklearn13496',
    'sklearn13142',
    'xarray4094',
    'sphinx7975',
    'sphinx8435',
    'pylint7228',
    'astropy6938',
    'astropy14995',
    'matplotlib23913',
    'matplotlib25079',
    'django13768',
    'django15252',
    'sympy18835',
)

_PARSER_BY_KEY = {
    'sklearn13496': 'pytest-v2',
    'sklearn13142': 'pytest-v2',
    'xarray4094': 'pytest',
    'sphinx7975': 'pytest-v2',
    'sphinx8435': 'pytest-v2',
    'pylint7228': 'pytest-options',
    'astropy6938': 'pytest-v2',
    'astropy14995': 'pytest-v2',
    'matplotlib23913': 'matplotlib',
    'matplotlib25079': 'matplotlib',
    'django13768': 'django',
    'django15252': 'django',
    'sympy18835': 'sympy',
}


def _sha(data: bytes) -> str:
    return sha256(data).hexdigest()


def _synthetic_task_and_logs(profile_key: str) -> tuple[NativeTaskSpec, bytes, str, str]:
    profile = REVIEWED_RUNNER_PROFILES[profile_key]
    if profile_key == 'django15252':
        spec = _django15252_spec()
        patch_bytes = b'diff --git a/tests/migrations/test_executor.py b/tests/migrations/test_executor.py\n'
        spec = replace(spec, test_patch_sha256=_sha(patch_bytes))
        return spec, patch_bytes, _django15252_baseline_log(spec), _django15252_gold_log(spec)
    parser_id = _PARSER_BY_KEY[profile_key]
    patch_bytes = f'diff --git a/tests/test_{profile_key}.py b/tests/test_{profile_key}.py\n'.encode()
    if profile_key == 'sympy18835':
        f2p, p2p = ('test_uniq',), ('test_ok',)
        baseline_log = 'test_uniq E\ntest_ok ok\n'
        gold_log = 'test_uniq ok\ntest_ok ok\n'
    elif parser_id == 'django':
        f2p = ('test_f2p (dispatch.tests.DispatcherTests)',)
        p2p = ('test_p2p (dispatch.tests.DispatcherTests)',)
        baseline_log = f'{f2p[0]} ... FAIL\n{p2p[0]} ... ok\n'
        gold_log = f'{f2p[0]} ... ok\n{p2p[0]} ... ok\n'
    else:
        f2p = (f'tests/test_{profile_key}.py::test_f2p',)
        p2p = (f'tests/test_{profile_key}.py::test_p2p',)
        baseline_log = f'FAILED {f2p[0]}\nPASSED {p2p[0]}\n'
        gold_log = f'PASSED {f2p[0]}\nPASSED {p2p[0]}\n'
    spec = NativeTaskSpec(
        instance_id=profile.pins.task_id,
        repository='owner/repo',
        version='1.0',
        base_commit='1' * 40,
        row_sha256=profile.expected_row_sha256,
        harness_commit='b8d53321b98c1193f9df999ff11d57ac5f5f551d',
        environment=NativeEnvironmentRequirements('3.9', 'testbed', ('python', '-m', 'pip', 'install', '-e', '.'), (), ()),
        test_argv=('pytest', '-rA'),
        test_environment=(),
        parser_id=parser_id,
        test_files=(f'tests/test_{profile_key}.py',),
        directives=(f'tests/test_{profile_key}.py',),
        test_patch_sha256=_sha(patch_bytes),
        fail_to_pass=f2p,
        pass_to_pass=p2p,
    )
    return spec, patch_bytes, baseline_log, gold_log


def _make_package_repo(root: Path, prefix: str) -> Path:
    pkg = root / Path(*prefix.split('/'))
    pkg.mkdir(parents=True)
    (pkg / '__init__.py').write_text('VALUE = 1\n', encoding='utf-8')
    target = pkg / 'core.py'
    target.write_text('def solve():\n    return 1\n', encoding='utf-8')
    (pkg / 'test_helper.py').write_text('X = 1\n', encoding='utf-8')
    return target


class NativeR6ProfilesClosureTests(RunConfigTestCase):
    def test_all_twenty_frozen_tasks_have_unique_closed_registrations(self):
        notls_tasks = {p.task_id for p in CANONICAL_NOTLS_PROFILES}
        self.assertEqual(len(notls_tasks), 19)
        self.assertEqual(notls_tasks | {'psf__requests-3362'}, ALL_TWENTY_TASKS)
        self.assertEqual(len({p.key for p in CANONICAL_NOTLS_PROFILES}), 19)
        self.assertEqual(len({p.label for p in CANONICAL_NOTLS_PROFILES}), 19)
        self.assertEqual(len({p.name_prefix for p in CANONICAL_NOTLS_PROFILES}), 19)
        for key in R63_PROFILE_KEYS:
            profile = REVIEWED_RUNNER_PROFILES[key]
            self.assertIs(REVIEWED_TASK_PROFILES[profile.pins.task_id], profile)
            self.assertIn(profile.pins, SEALABLE_NOTLS_PROFILES)
            self.assertIn(key, REVIEWED_NATIVE_SEAL_PROFILES)
            self.assertEqual(profile.pins.material_module, 'agent.evaluation.native_generic_candidate')
            self.assertEqual(profile.pins.runtime_module, 'agent.evaluation.native_generic_candidate')
            self.assertEqual(profile.pins.result_module, 'agent.evaluation.native_generic_candidate')
            self.assertEqual(profile.pins.prepared_type_name, 'PreparedGenericCandidate')
            self.assertRegex(profile.expected_row_sha256, r'^[a-f0-9]{64}$')
        self.assertIsNotNone(REVIEWED_RUNNER_PROFILES['django15252'].baseline_error_policy)
        self.assertIsNotNone(REVIEWED_RUNNER_PROFILES['sympy18835'].baseline_error_policy)
        for key in R63_PROFILE_KEYS:
            if key not in ('django15252', 'sympy18835'):
                self.assertIsNone(REVIEWED_RUNNER_PROFILES[key].baseline_error_policy)

    def test_validate_status_enforces_nobody_and_zero_capabilities(self):
        good = '\n'.join((
            'Uid:\t65534\t65534\t65534\t65534',
            'Gid:\t65534\t65534\t65534\t65534',
            'Groups:\t65534',
            'NoNewPrivs:\t1',
            'CapInh:\t0000000000000000',
            'CapPrm:\t0000000000000000',
            'CapEff:\t0000000000000000',
            'CapBnd:\t0000000000000000',
            'CapAmb:\t0000000000000000',
        ))
        self.assertTrue(validate_status(good))
        self.assertFalse(validate_status(good.replace('NoNewPrivs:\t1', 'NoNewPrivs:\t0')))
        self.assertFalse(validate_status(good.replace('CapEff:\t0000000000000000', 'CapEff:\t0000000000000001')))

    def test_all_thirteen_profiles_prepare_validate_and_reject_drift_and_illegal_edits(self):
        end = time.monotonic() + 120
        for key in R63_PROFILE_KEYS:
            with self.subTest(profile=key), tempfile.TemporaryDirectory() as tmp:
                profile = REVIEWED_RUNNER_PROFILES[key]
                prefix = profile.candidate_policy.editable_prefixes[0]
                task, test_patch, baseline_log, gold_log = _synthetic_task_and_logs(key)
                self.assertIs(reviewed_runner_profile_for_task(task), profile)

                root = Path(tmp).resolve()
                baseline = root / 'baseline'
                generation = root / 'generation'
                _make_package_repo(baseline, prefix)
                shutil.copytree(baseline, generation)
                model_sha = tree_fingerprint(baseline)
                target = generation / Path(*prefix.split('/')) / 'core.py'
                target.write_text('def solve():\n    return 2\n', encoding='utf-8')
                sealed = freeze_candidate(baseline, generation, profile.candidate_policy, root / 'snap')
                self.assertTrue(sealed.ok)

                prepared = prepare_generic_candidate(
                    profile,
                    sealed.snapshot,
                    baseline_root=baseline,
                    task=task,
                    test_patch=test_patch,
                    directory=root / 'prep',
                    execution_deadline=end,
                    expected_model_tree_sha256=model_sha,
                )
                self.assertIsInstance(prepared, PreparedGenericCandidate)
                validate_candidate_inputs(prepared, execution_deadline=end)

                edits_map = {
                    row['path']: row['after']
                    for row in json.loads((prepared.inputs / 'candidate.json').read_bytes())
                }
                validate_guest(
                    prepared,
                    {'native_log': baseline_log, 'exit_code': 1, 'native_stderr': '', 'edits': edits_map},
                    execution_deadline=end,
                )
                validate_guest(
                    prepared,
                    {'native_log': gold_log, 'exit_code': 0, 'native_stderr': '', 'edits': edits_map},
                    execution_deadline=end,
                )
                with self.assertRaises(ValueError):
                    validate_guest(
                        prepared,
                        {'native_log': gold_log, 'exit_code': 0, 'native_stderr': 'unexpected', 'edits': edits_map},
                        execution_deadline=end,
                    )
                # Tampering with prepared inputs fails drift validation.
                cfg = prepared.inputs / 'config.json'
                saved = cfg.read_bytes()
                cfg.write_bytes(saved + b' ')
                with self.assertRaises(ValueError):
                    validate_candidate_inputs(prepared, execution_deadline=end)
                cfg.write_bytes(saved)
                validate_candidate_inputs(prepared, execution_deadline=end)

                # Illegal test-helper edit under package prefix is rejected.
                bad_gen = root / 'bad-gen'
                shutil.copytree(baseline, bad_gen)
                (bad_gen / Path(*prefix.split('/')) / 'test_helper.py').write_text('X = 2\n', encoding='utf-8')
                bad_snap = freeze_candidate(baseline, bad_gen, profile.candidate_policy, root / 'bad-snap')
                self.assertTrue(bad_snap.ok)
                with self.assertRaisesRegex(ValueError, 'existing package Python'):
                    prepare_generic_candidate(
                        profile,
                        bad_snap.snapshot,
                        baseline_root=baseline,
                        task=task,
                        test_patch=test_patch,
                        directory=root / 'bad-prep',
                        execution_deadline=end,
                        expected_model_tree_sha256=model_sha,
                    )

    def test_all_thirteen_profiles_complete_production_graph_sqlite_seal_and_receipt_binding(self):
        for key in R63_PROFILE_KEYS:
            with self.subTest(profile=key), tempfile.TemporaryDirectory() as tmp:
                profile = REVIEWED_RUNNER_PROFILES[key]
                prefix = profile.candidate_policy.editable_prefixes[0]
                task, test_patch, baseline_log, gold_log = _synthetic_task_and_logs(key)

                root = Path(tmp).resolve()
                baseline = root / 'baseline'
                generation = root / 'generation'
                owner_root = root / 'owner'
                pandas = root / 'pandas' if key == 'xarray4094' else None
                if pandas is not None:
                    pandas.mkdir()
                control_root = root / 'control'
                runtime_root = root / 'runtime'
                _make_package_repo(baseline, prefix)
                shutil.copytree(baseline, generation)
                model_sha = tree_fingerprint(baseline)
                rel_target = f'{prefix}/core.py'

                with (
                    ownership.lease_owner(owner_root, pins=profile.pins) as lease,
                    patch.object(ownership, 'command', side_effect=AssertionError('no Docker RPC')),
                    patch.dict('os.environ', {
                        'PYTEST_DISABLE_PLUGIN_AUTOLOAD': '1',
                        'PYTHONDONTWRITEBYTECODE': '1',
                        'PYTEST_PLUGINS': '',
                        'PYTEST_ADDOPTS': '',
                        'PYTHONPATH': '',
                        'PYTHONHOME': '',
                    }),
                ):
                    identity = RunIdentity(
                        f'r63-run-{key}',
                        f'r63-thread-{key}',
                        task.instance_id,
                        WorkspaceIdentity.from_root(generation),
                    )
                    runner = GenericNoTlsNativeRunner(
                        profile,
                        task,
                        identity,
                        baseline_root=baseline,
                        generation_root=generation,
                        control_root=control_root,
                        runtime_root=runtime_root,
                        lease=lease,
                        owner_root=owner_root,
                        expected_model_tree_sha256=model_sha,
                        prepare_candidate=lambda snapshot, directory, end, p=profile, t=task, tp=test_patch, b=baseline, m=model_sha: prepare_generic_candidate(
                            p,
                            snapshot,
                            baseline_root=b,
                            task=t,
                            test_patch=tp,
                            directory=directory,
                            execution_deadline=end,
                            expected_model_tree_sha256=m,
                        ),
                        expected_image=profile.pins.image,
                        pandas_root=pandas,
                    )
                    admission = NativeAdmission(runner)
                    config = self.make_config(
                        root,
                        workspace_root=generation,
                        runtime_root=runtime_root,
                        verification_specs=(runner.spec,),
                        max_cost_usd=None,
                    )
                    request = StartRequest(
                        identity,
                        semantic_config_digest(config),
                        AgentCodeRevision('a' * 40, AgentRevisionStatus.KNOWN),
                    )

                    def fake_observe(prepared, active_lease, *, pins, timeout_seconds, execution_deadline,
                                     pandas_root=None):
                        self.assertEqual(pandas_root, pandas)
                        edits = json.loads((prepared.inputs / 'candidate.json').read_bytes())
                        is_gold = bool(edits)
                        payload = {
                            'phase': 'completed',
                            'candidate_import_verified': True,
                            'cleanup_children': True,
                            'source_unchanged': True,
                            'candidate_sha256': prepared.candidate_sha256,
                            'environment_sha256': prepared.environment_sha256,
                            'exit_code': 0 if is_gold else 1,
                            'native_log': gold_log if is_gold else baseline_log,
                            'native_stderr': '',
                            'edits': {row['path']: row['after'] for row in edits},
                        }
                        validate_guest(prepared, payload, execution_deadline=execution_deadline)
                        (prepared.directory / 'guest-result.json').write_text(json.dumps(payload), encoding='utf-8')
                        return {
                            'status': 'OBSERVED',
                            'pandas144_tree_sha256': 'b727bc7d1d876a17da443c46c682f288c30110a84c39a12231c84c471bdd0d6d',
                            'cleanup_complete': True,
                            'creation_unknown': False,
                            'gate_released': True,
                        }

                    def developer_apply(state):
                        (generation / Path(*rel_target.split('/'))).write_text(
                            'def solve():\n    return 2\n', encoding='utf-8'
                        )
                        return {
                            'developer_status': DeveloperStatus.COMPLETED,
                            'last_edit_result': EditResult(EditStatus.APPLIED, rel_target),
                        }

                    def factory(cfg, run_id, saver, clock):
                        return create_workflow_graph(
                            architect=lambda state: {
                                'implementation_plan': ImplementationPlan(
                                    tasks=[
                                        ImplementationTask(
                                            file_path=rel_target,
                                            logical_task=f'fix {key}',
                                            atomic_tasks=[AtomicTask(atomic_task=f'edit {rel_target}')],
                                        )
                                    ]
                                )
                            },
                            developer=developer_apply,
                            verification_specs=(runner.spec,),
                            verification_runner=runner,
                            workspace_root=cfg.workspace_root,
                            runtime_root=cfg.runtime_root,
                            durable_runtime=True,
                            clock=clock,
                            reviewed_inputs=admission,
                        ).compile(checkpointer=saver)

                    with patch.object(native_nontls_container, 'observe', side_effect=fake_observe):
                        result = start_run(config, request, {}, graph_factory=factory, clock=lambda: 100.0)

                    self.assertEqual(result.status, DurableRunStatus.COMPLETED, result)
                    self.assertEqual(result.state['outcome'], WorkflowOutcome.COMPLETED, result.state)
                    expected_seal = {'profile': key, 'status': 'CLEANED', 'code': 'owner_sealed'}
                    self.assertEqual(result.state['native_resource_seal'], expected_seal)
                    with closing(sqlite3.connect(runtime_root / 'checkpoints.sqlite', check_same_thread=False)) as conn:
                        saver = SqliteSaver(conn, serde=checkpoint_serializer())
                        cp = saver.get_tuple({'configurable': {'thread_id': identity.thread_id}})
                        self.assertEqual(cp.checkpoint['channel_values']['native_resource_seal'], expected_seal)

                audit = runner.bind_attempts(result, runtime_root=runtime_root)
                self.assertTrue(audit.resolved, audit)
                self.assertEqual(len(audit.bindings), 2)

    def test_interrupt_and_unconfirmed_creation_recovery_fails_closed_for_r63_profiles(self):
        for key in ('sklearn13496', 'django15252', 'sympy18835'):
            with self.subTest(profile=key), tempfile.TemporaryDirectory() as tmp:
                profile = REVIEWED_RUNNER_PROFILES[key]
                root = Path(tmp).resolve()
                owner_root = root / 'owner'
                with (
                    ownership.lease_owner(owner_root, pins=profile.pins) as lease,
                    patch.object(ownership, 'command', side_effect=AssertionError('no Docker RPC')),
                ):
                    name = profile.pins.name_prefix + 'a' * 32
                    ownership.begin_container(lease, name, owner_root, 'sha256:' + 'b' * 64, pins=profile.pins)
                    # Simulate abrupt interrupt before confirm_container.
                recovered = ownership.recover(owner_root, pins=profile.pins)
                self.assertEqual(recovered['status'], 'UNKNOWN')
                self.assertFalse(recovered['cleanup_complete'])
                self.assertFalse(recovered['restart_permitted'])
                self.assertIn('creation_rpc_outcome_unknown', recovered['issues'])

        # Confirmed container interrupted before exit is cleaned deterministically by recover().
        profile = REVIEWED_RUNNER_PROFILES['django13768']
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            owner_root = root / 'owner'
            cid = 'd' * 64
            name = profile.pins.name_prefix + '1' * 32
            present = [True]
            removed = []
            inspect_value = {}

            def rpc(*args, **kwargs):
                if args[0] == 'inspect':
                    data = json.dumps([inspect_value]).encode()
                elif args[0] == 'rm':
                    removed.append(args[-1])
                    present[0] = False
                    data = b''
                else:
                    data = cid.encode() if present[0] else b''
                return SimpleNamespace(returncode=0, stdout=data, stderr=b'')

            with patch.object(ownership, 'command', side_effect=rpc):
                with ownership.lease_owner(owner_root, pins=profile.pins) as lease:
                    ownership.begin_container(lease, name, owner_root, 'sha256:' + 'b' * 64, pins=profile.pins)
                    inspect_value.update({
                        'Id': cid,
                        'Name': '/' + name,
                        'Image': 'sha256:' + 'b' * 64,
                        'Created': '2026-12-15T00:00:00Z',
                        'Config': {
                            'Image': profile.pins.image,
                            'Labels': {'org.opencontainers.image.version': '22.04', profile.pins.label: lease['owner']},
                        },
                    })
                    ownership.confirm_container(lease, name, inspect_value, pins=profile.pins)
            self.assertEqual(removed, [cid])
            final = ownership.recover(owner_root, pins=profile.pins)
            self.assertEqual(final['status'], 'CLEANED')
            self.assertTrue(final['cleanup_complete'])
            self.assertFalse(final['restart_permitted'])

    def test_error_baseline_profiles_still_reject_post_error_in_production_graph(self):
        for key in ('django15252', 'sympy18835'):
            with self.subTest(profile=key), tempfile.TemporaryDirectory() as tmp:
                profile = REVIEWED_RUNNER_PROFILES[key]
                prefix = profile.candidate_policy.editable_prefixes[0]
                task, test_patch, baseline_log, _ = _synthetic_task_and_logs(key)
                root = Path(tmp).resolve()
                baseline = root / 'baseline'
                generation = root / 'generation'
                owner_root = root / 'owner'
                control_root = root / 'control'
                runtime_root = root / 'runtime'
                _make_package_repo(baseline, prefix)
                shutil.copytree(baseline, generation)
                model_sha = tree_fingerprint(baseline)
                rel_target = f'{prefix}/core.py'

                with (
                    ownership.lease_owner(owner_root, pins=profile.pins) as lease,
                    patch.object(ownership, 'command', side_effect=AssertionError('no Docker RPC')),
                    patch.dict('os.environ', {
                        'PYTEST_DISABLE_PLUGIN_AUTOLOAD': '1',
                        'PYTHONDONTWRITEBYTECODE': '1',
                        'PYTEST_PLUGINS': '',
                        'PYTEST_ADDOPTS': '',
                        'PYTHONPATH': '',
                        'PYTHONHOME': '',
                    }),
                ):
                    identity = RunIdentity(
                        f'r63-posterr-{key}',
                        f'r63-posterr-thread-{key}',
                        task.instance_id,
                        WorkspaceIdentity.from_root(generation),
                    )
                    runner = GenericNoTlsNativeRunner(
                        profile,
                        task,
                        identity,
                        baseline_root=baseline,
                        generation_root=generation,
                        control_root=control_root,
                        runtime_root=runtime_root,
                        lease=lease,
                        owner_root=owner_root,
                        expected_model_tree_sha256=model_sha,
                        prepare_candidate=lambda snapshot, directory, end, p=profile, t=task, tp=test_patch, b=baseline, m=model_sha: prepare_generic_candidate(
                            p,
                            snapshot,
                            baseline_root=b,
                            task=t,
                            test_patch=tp,
                            directory=directory,
                            execution_deadline=end,
                            expected_model_tree_sha256=m,
                        ),
                        expected_image=profile.pins.image,
                    )
                    admission = NativeAdmission(runner)
                    config = self.make_config(
                        root,
                        workspace_root=generation,
                        runtime_root=runtime_root,
                        verification_specs=(runner.spec,),
                        max_cost_usd=None,
                    )
                    request = StartRequest(
                        identity,
                        semantic_config_digest(config),
                        AgentCodeRevision('a' * 40, AgentRevisionStatus.KNOWN),
                    )

                    def fake_observe_always_error(prepared, active_lease, *, pins, timeout_seconds, execution_deadline):
                        edits = json.loads((prepared.inputs / 'candidate.json').read_bytes())
                        payload = {
                            'phase': 'completed',
                            'candidate_import_verified': True,
                            'cleanup_children': True,
                            'source_unchanged': True,
                            'candidate_sha256': prepared.candidate_sha256,
                            'environment_sha256': prepared.environment_sha256,
                            'exit_code': 1,
                            'native_log': baseline_log,
                            'native_stderr': '',
                            'edits': {row['path']: row['after'] for row in edits},
                        }
                        validate_guest(prepared, payload, execution_deadline=execution_deadline)
                        (prepared.directory / 'guest-result.json').write_text(json.dumps(payload), encoding='utf-8')
                        return {
                            'status': 'OBSERVED',
                            'cleanup_complete': True,
                            'creation_unknown': False,
                            'gate_released': True,
                        }

                    def developer_wrong(state):
                        (generation / Path(*rel_target.split('/'))).write_text(
                            'def solve():\n    return 999\n', encoding='utf-8'
                        )
                        return {
                            'developer_status': DeveloperStatus.COMPLETED,
                            'last_edit_result': EditResult(EditStatus.APPLIED, rel_target),
                        }

                    def factory(cfg, run_id, saver, clock):
                        return create_workflow_graph(
                            architect=lambda state: {
                                'implementation_plan': ImplementationPlan(
                                    tasks=[
                                        ImplementationTask(
                                            file_path=rel_target,
                                            logical_task=f'wrong edit {key}',
                                            atomic_tasks=[AtomicTask(atomic_task=f'edit {rel_target}')],
                                        )
                                    ]
                                )
                            },
                            developer=developer_wrong,
                            verification_specs=(runner.spec,),
                            verification_runner=runner,
                            workspace_root=cfg.workspace_root,
                            runtime_root=cfg.runtime_root,
                            durable_runtime=True,
                            clock=clock,
                            reviewed_inputs=admission,
                        ).compile(checkpointer=saver)

                    with patch.object(native_nontls_container, 'observe', side_effect=fake_observe_always_error):
                        result = start_run(config, request, {}, graph_factory=factory, clock=lambda: 100.0)

                    self.assertEqual(result.status, DurableRunStatus.COMPLETED)
                    self.assertEqual(result.state['outcome'], WorkflowOutcome.FAILED)
                    self.assertEqual(
                        result.state['native_resource_seal'],
                        {'profile': key, 'status': 'CLEANED', 'code': 'owner_sealed'},
                    )
                    # Post attempt failed closed with EXECUTION_ERROR (never admitted as valid binary pass/fail).
                    post_attempts = [a for a in result.state['verification_attempts'] if a.phase == 'post']
                    self.assertEqual(len(post_attempts), 1)
                    self.assertEqual(post_attempts[0].result.status, VerificationCheckStatus.EXECUTION_ERROR)
                    self.assertFalse(result.state["acceptance"].accepted)

                audit = runner.bind_attempts(result, runtime_root=runtime_root)
                self.assertFalse(audit.resolved)
                self.assertEqual(audit.issues, ("graph_outcome_not_accepted",))
                self.assertEqual(len(audit.bindings), 2)

    def test_missing_post_cases_have_a_distinct_guest_rejection(self):
        from agent.evaluation.native_result import NativeCaseRejection

        task, _, _, _ = _synthetic_task_and_logs("django15252")
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "inputs").mkdir()
        (root / "inputs/candidate.json").write_bytes(b"[]")
        prepared = PreparedGenericCandidate("django15252", root, root, task,
            "a"*64, "b"*64, "c"*64, "d"*64, task.test_patch_sha256, "django")
        payload = dict(native_log="", exit_code=1, native_stderr="", edits={})
        with self.assertRaises(NativeCaseRejection):
            validate_guest(prepared, payload, execution_deadline=time.monotonic()+30)
        for changed in (dict(exit_code=2), dict(edits={"x":"tampered"}), dict(native_stderr="error")):
            with self.assertRaises(ValueError) as error:
                validate_guest(prepared, dict(payload, **changed), execution_deadline=time.monotonic()+30)
            self.assertNotIsInstance(error.exception, NativeCaseRejection)

    def test_generic_candidate_security_hardening_edges(self):
        end = time.monotonic() + 120
        profile = REVIEWED_RUNNER_PROFILES['django15252']
        task, test_patch, baseline_log, gold_log = _synthetic_task_and_logs('django15252')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            baseline = root / 'baseline'
            generation = root / 'generation'
            _make_package_repo(baseline, 'django')
            shutil.copytree(baseline, generation)
            model_sha = tree_fingerprint(baseline)
            (generation / 'django' / 'core.py').write_text('def solve():\n    return 2\n', encoding='utf-8')
            sealed = freeze_candidate(baseline, generation, profile.candidate_policy, root / 'snap')
            self.assertTrue(sealed.ok)

            # Reject case-colliding reserved names, duplicate casefolded names, trailing dots, and device names.
            for bad_support in (
                {'SHIM.PY': b'x'},
                {'Config.json': b'x'},
                {'helper.py': b'1', 'HELPER.PY': b'2'},
                {'trailing.': b'x'},
                {'CON.py': b'x'},
            ):
                with self.subTest(bad_support=bad_support), self.assertRaises(ValueError):
                    prepare_generic_candidate(
                        profile,
                        sealed.snapshot,
                        baseline_root=baseline,
                        task=task,
                        test_patch=test_patch,
                        directory=root / f'bad-{abs(hash(tuple(bad_support)))}',
                        execution_deadline=end,
                        expected_model_tree_sha256=model_sha,
                        support_files=bad_support,
                    )

            prepared = prepare_generic_candidate(
                profile,
                sealed.snapshot,
                baseline_root=baseline,
                task=task,
                test_patch=test_patch,
                directory=root / 'prep',
                execution_deadline=end,
                expected_model_tree_sha256=model_sha,
            )
            edits_map = {
                row['path']: row['after']
                for row in json.loads((prepared.inputs / 'candidate.json').read_bytes())
            }

            # Django 15252 validate_guest accepts clean binary failing post (e.g. partial fix / P2P regression),
            # while still rejecting tampered ERROR logs.
            binary_failing_post = gold_log.replace(f'{SCHEMA_CASE} ... ok', f'{SCHEMA_CASE} ... FAIL', 1)
            validate_guest(
                prepared,
                {'native_log': binary_failing_post, 'exit_code': 1, 'native_stderr': '', 'edits': edits_map},
                execution_deadline=end,
            )
            tampered_error = baseline_log.replace('django.db.migrations.exceptions.MigrationSchemaMissing:', 'RuntimeError:', 1)
            with self.assertRaises(ValueError):
                validate_guest(
                    prepared,
                    {'native_log': tampered_error, 'exit_code': 1, 'native_stderr': '', 'edits': edits_map},
                    execution_deadline=end,
                )

            # validate_guest rejects tampered prepared.task type or row_sha256.
            for bad_prepared in (
                replace(prepared, task=object()),
                replace(prepared, task=replace(task, row_sha256='0' * 64)),
            ):
                with self.assertRaises(ValueError):
                    validate_guest(
                        bad_prepared,
                        {'native_log': gold_log, 'exit_code': 0, 'native_stderr': '', 'edits': edits_map},
                        execution_deadline=end,
                    )

            # validate_candidate_inputs rejects tampered package_prefix, test_patch hash, support_sha256, or extra subdir.
            for bad_prepared in (
                replace(prepared, package_prefix='other'),
                replace(prepared, expected_test_patch_sha256='0' * 64),
                replace(prepared, support_sha256=(('SHIM.PY', 'a' * 64),)),
                replace(prepared, support_sha256='not-a-tuple'),
            ):
                with self.assertRaises(ValueError):
                    validate_candidate_inputs(bad_prepared, execution_deadline=end)

            extra_dir = prepared.inputs / 'empty_dir'
            extra_dir.mkdir()
            with self.assertRaises(ValueError):
                validate_candidate_inputs(
                    replace(prepared, inputs_sha256=tree_fingerprint(prepared.inputs)),
                    execution_deadline=end,
                )
            extra_dir.rmdir()
            validate_candidate_inputs(prepared, execution_deadline=end)

    def test_django_profile_propagates_8192_max_entries_to_capture_tree_and_fingerprint(self):
        from agent.evaluation import native_generic_candidate, native_generic_runner, repository_observer
        end = time.monotonic() + 120
        profile = REVIEWED_RUNNER_PROFILES['django15252']
        task, test_patch, _, _ = _synthetic_task_and_logs('django15252')
        seen_limits: list[tuple[str, int]] = []
        real_capture = repository_observer.capture_tree
        real_fp = repository_observer.tree_fingerprint

        def spy_capture(root, *, max_entries=4096):
            seen_limits.append(('capture', max_entries))
            return real_capture(root, max_entries=max_entries)

        def spy_fp(root, *, max_entries=4096):
            seen_limits.append(('fp', max_entries))
            return real_fp(root, max_entries=max_entries)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            baseline = root / 'baseline'
            generation = root / 'generation'
            owner_root = root / 'owner'
            _make_package_repo(baseline, 'django')
            shutil.copytree(baseline, generation)
            model_sha = real_fp(baseline)
            identity = RunIdentity(
                'r63-limit-run', 'r63-limit-thread', task.instance_id, WorkspaceIdentity.from_root(generation)
            )
            with (
                ownership.lease_owner(owner_root, pins=profile.pins) as lease,
                patch.object(ownership, 'command', side_effect=AssertionError('no Docker RPC')),
                patch.object(native_generic_candidate, 'capture_tree', side_effect=spy_capture),
                patch.object(native_generic_candidate, 'tree_fingerprint', side_effect=spy_fp),
                patch.object(native_generic_runner, 'capture_tree', side_effect=spy_capture),
                patch.object(native_generic_runner, 'tree_fingerprint', side_effect=spy_fp),
            ):
                runner = GenericNoTlsNativeRunner(
                    profile,
                    task,
                    identity,
                    baseline_root=baseline,
                    generation_root=generation,
                    control_root=root / 'control',
                    runtime_root=root / 'runtime',
                    lease=lease,
                    owner_root=owner_root,
                    expected_model_tree_sha256=model_sha,
                    prepare_candidate=lambda snapshot, directory, deadline: prepare_generic_candidate(
                        profile,
                        snapshot,
                        baseline_root=baseline,
                        task=task,
                        test_patch=test_patch,
                        directory=directory,
                        execution_deadline=deadline,
                        expected_model_tree_sha256=model_sha,
                    ),
                    expected_image=profile.pins.image,
                )
                self.assertTrue(runner.permits(runner.spec, generation))
                self.assertEqual(sha256(runner._source()).hexdigest(), model_sha)
                sealed = freeze_candidate(baseline, generation, profile.candidate_policy, root / 'snap')
                self.assertTrue(sealed.ok)
                prepared = prepare_generic_candidate(
                    profile,
                    sealed.snapshot,
                    baseline_root=baseline,
                    task=task,
                    test_patch=test_patch,
                    directory=root / 'prep',
                    execution_deadline=end,
                    expected_model_tree_sha256=model_sha,
                )
                validate_candidate_inputs(prepared, execution_deadline=end)
        self.assertIn(('fp', 8192), seen_limits)
        self.assertIn(('capture', 8192), seen_limits)


if __name__ == '__main__':
    unittest.main()
