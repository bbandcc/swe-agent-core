"""Strict baseline traceback projection for django__django-15252 only."""
from dataclasses import replace
import unittest

from agent.evaluation.native_django_baseline import (
    DJANGO15252_ROW_SHA256,
    DJANGO15252_TASK_ID,
    MIGRATION_CASE,
    MIGRATION_EXCEPTION,
    MIGRATION_FINAL,
    MIGRATION_LABEL,
    SCHEMA_CASE,
    SCHEMA_FINAL,
    project_django15252_baseline_log,
)
from agent.evaluation.native_log import parse_native_log
from agent.evaluation.native_result import (
    NativeAttemptIdentity,
    REVIEWED_BASELINE_ERROR_POLICIES,
    grade_native_attempts,
    validate_native_attempt,
)
from agent.evaluation.native_task_spec import NativeEnvironmentRequirements, NativeTaskSpec


def _django15252_spec() -> NativeTaskSpec:
    p2p = tuple(f'test_p2p_{i:02d} (migrations.test_executor.ExecutorTests)' for i in range(34))
    return NativeTaskSpec(
        DJANGO15252_TASK_ID,
        'django/django',
        '4.1',
        '361bb8f786f112ee275be136795c0b1ecefff928',
        DJANGO15252_ROW_SHA256,
        'b8d53321b98c1193f9df999ff11d57ac5f5f551d',
        NativeEnvironmentRequirements('3.9', 'testbed', ('python', '-m', 'pip', 'install', '-e', '.'), (), ()),
        ('./tests/runtests.py', '--verbosity', '2', '--settings=test_sqlite', '--parallel', '1',
         'backends.base.test_creation', 'migrations.test_executor'),
        (),
        'django',
        ('tests/backends/base/test_creation.py', 'tests/migrations/test_executor.py'),
        ('backends.base.test_creation', 'migrations.test_executor'),
        '1' * 64,
        (SCHEMA_CASE, MIGRATION_LABEL),
        p2p,
    )


def _django15252_baseline_log(spec: NativeTaskSpec) -> str:
    progress = [
        'System check identified no issues (0 silenced).',
        f'{SCHEMA_CASE} ... FAIL',
        MIGRATION_CASE,
        f'{MIGRATION_LABEL} ... ERROR',
        *(f'{case} ... ok' for case in spec.pass_to_pass),
        '',
        '=' * 70,
        f'ERROR: {MIGRATION_CASE}',
        MIGRATION_LABEL,
        '-' * 70,
        'Traceback (most recent call last):',
        '  File "/scratch/runtime/django/db/migrations/recorder.py", line 70, in ensure_schema',
        '    raise MigrationSchemaMissing("Unable to create the django_migrations table (%s)" % exc)',
        MIGRATION_FINAL,
        '',
        '=' * 70,
        f'FAIL: {SCHEMA_CASE}',
        '-' * 70,
        'Traceback (most recent call last):',
        '  File "/scratch/runtime/tests/backends/base/test_creation.py", line 104, in test_migrate_test_setting_false_ensure_schema',
        '    mocked_ensure_schema.assert_not_called()',
        SCHEMA_FINAL[0],
        SCHEMA_FINAL[1],
        '',
        '-' * 70,
        'Ran 36 tests in 1.866s',
        '',
        'FAILED (failures=1, errors=1)',
        '',
    ]
    return '\n'.join(progress)


def _django15252_gold_log(spec: NativeTaskSpec) -> str:
    lines = [
        'System check identified no issues (0 silenced).',
        f'{SCHEMA_CASE} ... ok',
        MIGRATION_CASE,
        f'{MIGRATION_LABEL} ... ok',
        *(f'{case} ... ok' for case in spec.pass_to_pass),
        '',
        '-' * 70,
        'Ran 36 tests in 1.120s',
        '',
        'OK',
        '',
    ]
    return '\n'.join(lines)


class NativeDjangoBaselineTests(unittest.TestCase):
    def setUp(self):
        self.spec = _django15252_spec()
        self.roster = self.spec.fail_to_pass + self.spec.pass_to_pass
        self.baseline_log = _django15252_baseline_log(self.spec)
        self.gold_log = _django15252_gold_log(self.spec)
        self.policy = REVIEWED_BASELINE_ERROR_POLICIES[DJANGO15252_TASK_ID]
        self.before_id = NativeAttemptIdentity(
            self.spec.instance_id, self.spec.row_sha256,
            'swebench/image@sha256:' + 'b' * 64, 'c' * 64, 'd' * 64, '1' * 32, 'baseline', 0,
        )
        self.after_id = replace(self.before_id, source_sha256='e' * 64, attempt_id='2' * 32, phase='post')

    def test_projection_strips_only_the_two_exact_duplicate_headers(self):
        raw = parse_native_log('django', self.baseline_log, self.roster)
        self.assertEqual(raw.issues, ('unexpected_failure',))
        projected, reasons = project_django15252_baseline_log(self.spec, self.baseline_log)
        self.assertEqual(reasons, {
            'migrations.test_executor.ExecutorTests.test_migrate_skips_schema_creation': ('ERROR', MIGRATION_EXCEPTION),
            'backends.base.test_creation.TestDbCreationTests.test_migrate_test_setting_false_ensure_schema': ('FAILED', 'AssertionError'),
        })
        self.assertEqual(len(self.baseline_log.splitlines()) - len(projected.splitlines()), 2)
        parsed = parse_native_log('django', projected, self.roster)
        self.assertTrue(parsed.complete)
        self.assertEqual(parsed.issues, ())
        self.assertEqual(parsed.cases, raw.cases)
        self.assertEqual(parsed.case_origins, raw.case_origins)

    def test_projection_rejects_tampered_headers_exceptions_totals_or_control_chars(self):
        mutations = (
            ('ERROR: test_migrate_skips_schema_creation', 'ERROR: unexpected_case'),
            (MIGRATION_EXCEPTION + ':', 'RuntimeError:'),
            ('FAILED (failures=1, errors=1)', 'FAILED (failures=1, errors=2)'),
            (MIGRATION_CASE + '\n', 'test_migrate_skips_schema_creation (unknown.ExecutorTests)\n'),
            ('Ran 36 tests', 'Ran 35 tests'),
            ('System check', '\x1b[31mSystem check'),
            ('System check', 'System\x00check'),
            ('System check', 'System\x0ccheck'),
        )
        for before, after in mutations:
            with self.subTest(before=before, after=after):
                self.assertIn(before, self.baseline_log)
                with self.assertRaises(ValueError):
                    project_django15252_baseline_log(self.spec, self.baseline_log.replace(before, after, 1))

    def test_projection_rejects_wrong_spec_identity_or_parser(self):
        for bad_spec in (
            replace(self.spec, instance_id='django__django-13768'),
            replace(self.spec, row_sha256='0' * 64),
            replace(self.spec, parser_id='pytest'),
        ):
            with self.subTest(spec=bad_spec.instance_id):
                with self.assertRaises(ValueError):
                    project_django15252_baseline_log(bad_spec, self.baseline_log)

    def test_django15252_resolves_with_reviewed_policy_and_fails_closed_without_or_on_post(self):
        without_policy = validate_native_attempt(
            self.spec, self.before_id, expected_identity=self.before_id,
            log=self.baseline_log, exit_code=1, completed=True, cleanup_complete=True,
        )
        self.assertFalse(without_policy.valid)
        self.assertIn('unexpected_failure', without_policy.issues)
        self.assertIn('non_binary_case_status', without_policy.issues)

        before = validate_native_attempt(
            self.spec, self.before_id, expected_identity=self.before_id,
            log=self.baseline_log, exit_code=1, completed=True, cleanup_complete=True,
            baseline_error_policy=self.policy,
        )
        self.assertTrue(before.valid, before.issues)

        gold = validate_native_attempt(
            self.spec, self.after_id, expected_identity=self.after_id,
            log=self.gold_log, exit_code=0, completed=True, cleanup_complete=True,
            baseline_error_policy=self.policy,
        )
        self.assertTrue(gold.valid, gold.issues)
        graded = grade_native_attempts(self.spec, (before, gold), baseline_error_policy=self.policy)
        self.assertTrue(graded.resolved, graded.issues)

        # Post attempt with the same baseline ERROR log must NEVER be admitted.
        wrong_post = validate_native_attempt(
            self.spec, self.after_id, expected_identity=self.after_id,
            log=self.baseline_log, exit_code=1, completed=True, cleanup_complete=True,
            baseline_error_policy=self.policy,
        )
        self.assertFalse(wrong_post.valid)
        self.assertIn('non_binary_case_status', wrong_post.issues)
        self.assertIn('unexpected_failure', wrong_post.issues)

        # Tampered baseline log with policy enabled must fail closed.
        tampered = validate_native_attempt(
            self.spec, self.before_id, expected_identity=self.before_id,
            log=self.baseline_log.replace(MIGRATION_EXCEPTION + ':', 'RuntimeError:', 1),
            exit_code=1, completed=True, cleanup_complete=True,
            baseline_error_policy=self.policy,
        )
        self.assertFalse(tampered.valid)
        self.assertIn('baseline_traceback_review_failed', tampered.issues)


if __name__ == '__main__':
    unittest.main()
