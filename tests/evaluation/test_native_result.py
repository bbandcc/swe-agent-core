"""Native result data contracts do not grant execution admission."""
from dataclasses import replace
import unittest

from agent.evaluation.native_result import (
    NativeAttemptIdentity, NativeBaselineErrorPolicy, REVIEWED_BASELINE_ERROR_POLICIES,
    grade_native_attempts, reviewed_baseline_error_policy, validate_native_attempt,
)
from agent.evaluation.native_task_spec import NativeEnvironmentRequirements, NativeTaskSpec


class NativeResultTests(unittest.TestCase):
    def setUp(self):
        self.spec = NativeTaskSpec('psf__requests-3362', 'psf/requests', '2.10', '0'*40,
            'a'*64, '1'*40, NativeEnvironmentRequirements('3.9', 'testbed', ('pip',), (), ()),
            ('pytest',), (), 'pytest', ('tests/test_a.py',), ('tests/test_a.py',),
            '2'*64, ('f2p',), ('p2p',))
        self.before = NativeAttemptIdentity(self.spec.instance_id, self.spec.row_sha256,
            'swebench/image@sha256:'+'b'*64, 'c'*64, 'd'*64, '1'*32, 'baseline', 0)
        self.after = replace(self.before, source_sha256='e'*64, attempt_id='2'*32, phase='post')

    def attempt(self, identity, log, exit_code):
        return validate_native_attempt(self.spec, identity, expected_identity=identity,
            log=log, exit_code=exit_code, completed=True, cleanup_complete=True)

    def test_exact_completed_baseline_and_post_resolve(self):
        before = self.attempt(self.before, 'FAILED f2p\nPASSED p2p\n', 1)
        after = self.attempt(self.after, 'PASSED f2p\nPASSED p2p\n', 0)
        self.assertTrue(before.valid)
        self.assertTrue(after.valid)
        self.assertTrue(grade_native_attempts(self.spec, (before, after)).resolved)

    def test_unchanged_final_source_cannot_be_claimed_as_a_fix(self):
        before = self.attempt(self.before, 'FAILED f2p\nPASSED p2p\n', 1)
        after = self.attempt(replace(self.after, source_sha256=self.before.source_sha256),
            'PASSED f2p\nPASSED p2p\n', 0)
        self.assertFalse(grade_native_attempts(self.spec, (before, after)).resolved)

    def test_each_observed_identity_field_is_bound_to_external_expectation(self):
        changes = dict(task_id='another-task', row_sha256='3'*64,
            image='other/image@sha256:'+'4'*64, environment_sha256='5'*64,
            source_sha256='6'*64, attempt_id='7'*32, phase='baseline', repair_attempt=1)
        for field, value in changes.items():
            with self.subTest(field=field):
                observed = replace(self.after, **{field: value})
                result = validate_native_attempt(self.spec, observed, expected_identity=self.after,
                    log='PASSED f2p\nPASSED p2p\n', exit_code=0,
                    completed=True, cleanup_complete=True)
                self.assertFalse(result.valid)
                self.assertIn('attempt_identity_mismatch', result.issues)

    def test_incomplete_or_unknown_cleanup_cannot_be_success(self):
        for flags in ((False, True), (True, False), (1, True), (True, 1), (None, None)):
            with self.subTest(flags=flags):
                result = validate_native_attempt(self.spec, self.after, expected_identity=self.after,
                    log='PASSED f2p\nPASSED p2p\n', exit_code=0,
                    completed=flags[0], cleanup_complete=flags[1])
                self.assertFalse(result.valid)

    def test_statuses_and_exit_codes_must_both_be_real_binary_results(self):
        for status, code in (('ERROR', 1), ('SKIPPED', 0), ('XFAIL', 0), ('XPASS', 0),
                             ('PASSED', 1), ('FAILED', 0), ('PASSED', None),
                             ('PASSED', 2), ('PASSED', -9), ('PASSED', False)):
            with self.subTest(status=status, code=code):
                self.assertFalse(self.attempt(self.after, status+' f2p\nPASSED p2p\n', code).valid)

    def test_missing_conflicting_or_extra_failure_is_never_hidden_by_roster(self):
        for log in ('PASSED p2p\n', 'PASSED f2p\nFAILED f2p\nPASSED p2p\n',
                    'PASSED f2p\nPASSED p2p\nERROR unrelated\n',
                    'PASSED f2p\x00\nPASSED p2p\n'):
            with self.subTest(log=log):
                self.assertFalse(self.attempt(self.after, log, 0).valid)

    def test_preexisting_or_unfixed_failures_are_not_resolved(self):
        variants = (('PASSED f2p\nPASSED p2p\n', 0, 'PASSED f2p\nPASSED p2p\n', 0),
                    ('FAILED f2p\nFAILED p2p\n', 1, 'PASSED f2p\nPASSED p2p\n', 0),
                    ('FAILED f2p\nPASSED p2p\n', 1, 'FAILED f2p\nPASSED p2p\n', 1),
                    ('FAILED f2p\nPASSED p2p\n', 1, 'PASSED f2p\nFAILED p2p\n', 1))
        for old, old_code, new, new_code in variants:
            with self.subTest(old=old, new=new):
                result = grade_native_attempts(self.spec, (
                    self.attempt(self.before, old, old_code), self.attempt(self.after, new, new_code)))
                self.assertFalse(result.resolved)

    def test_attempts_require_exact_sequence_and_unique_identifiers(self):
        before = self.attempt(self.before, 'FAILED f2p\nPASSED p2p\n', 1)
        after = self.attempt(self.after, 'PASSED f2p\nPASSED p2p\n', 0)
        wrong_post = self.attempt(replace(self.after, repair_attempt=1), 'PASSED f2p\nPASSED p2p\n', 0)
        duplicate_id = self.attempt(replace(self.after, attempt_id=self.before.attempt_id),
            'PASSED f2p\nPASSED p2p\n', 0)
        for attempts in ((), (before,), (before, wrong_post), (before, duplicate_id),
                         (after, before), (before, after, after), (before, after)*3):
            with self.subTest(attempts=attempts):
                self.assertFalse(grade_native_attempts(self.spec, attempts).resolved)

    def test_valid_bounded_repair_chain_keeps_all_intermediate_evidence(self):
        before = self.attempt(self.before, 'FAILED f2p\nPASSED p2p\n', 1)
        post = self.attempt(self.after, 'FAILED f2p\nFAILED p2p\n', 1)
        repair = self.attempt(replace(self.after, attempt_id='3'*32, repair_attempt=1,
            source_sha256='8'*64), 'PASSED f2p\nPASSED p2p\n', 0)
        self.assertTrue(grade_native_attempts(self.spec, (before, post, repair)).resolved)
        bad_post = replace(post, issues=('cleanup_unknown',))
        self.assertFalse(grade_native_attempts(self.spec, (before, bad_post, repair)).resolved)

    def test_feedback_requires_remaining_f2p_and_progress(self):
        from agent.verification import RepairPolicy
        policy = RepairPolicy.BOUNDED_F2P_FEEDBACK
        before = self.attempt(self.before, 'FAILED f2p\nPASSED p2p\n', 1)
        post = self.attempt(self.after, 'FAILED f2p\nPASSED p2p\n', 1)
        final = self.attempt(replace(self.after, attempt_id='3'*32, repair_attempt=1,
            source_sha256='8'*64), 'PASSED f2p\nPASSED p2p\n', 0)
        def grade(*chain):
            return grade_native_attempts(self.spec, (before, *chain), repair_policy=policy)
        self.assertTrue(grade(post, final).resolved)
        passed = self.attempt(self.after, 'PASSED f2p\nPASSED p2p\n', 0)
        self.assertIn('repair_without_regression', grade(passed, final).issues)
        repeated = replace(post, identity=replace(self.after, attempt_id='4'*32, repair_attempt=1))
        last = replace(final, identity=replace(final.identity, repair_attempt=2))
        self.assertIn('repair_stagnated', grade(post, repeated, last).issues)
        self.assertFalse(grade_native_attempts(self.spec, (before, post, final),
            repair_policy=policy.value).resolved)

    def test_only_regression_can_authorize_a_following_repair(self):
        before = self.attempt(self.before, 'FAILED f2p\nPASSED p2p\n', 1)
        repair = self.attempt(replace(self.after, attempt_id='3'*32, repair_attempt=1,
            source_sha256='8'*64), 'PASSED f2p\nPASSED p2p\n', 0)
        for log, code in (('FAILED f2p\nPASSED p2p\n',1), ('PASSED f2p\nPASSED p2p\n',0)):
            with self.subTest(log=log):
                post = self.attempt(self.after,log,code)
                result = grade_native_attempts(self.spec,(before,post,repair))
                self.assertFalse(result.resolved)
                self.assertIn('repair_without_regression',result.issues)

    def test_environment_and_image_cannot_change_across_individually_valid_attempts(self):
        before = self.attempt(self.before, 'FAILED f2p\nPASSED p2p\n', 1)
        for updates in (dict(environment_sha256='8'*64), dict(image='other/image@sha256:'+'9'*64)):
            after = self.attempt(replace(self.after, **updates), 'PASSED f2p\nPASSED p2p\n', 0)
            self.assertTrue(after.valid)
            self.assertIn('cross_attempt_identity_mismatch',
                grade_native_attempts(self.spec, (before, after)).issues)

    def test_raw_origins_must_match_even_when_normalized_case_ids_match(self):
        self.spec = replace(self.spec, parser_id='pytest-options', fail_to_pass=('f2p[/a]',))
        before = self.attempt(self.before, 'FAILED f2p[/one/a]\nPASSED p2p\n', 1)
        after = self.attempt(self.after, 'PASSED f2p[/two/a]\nPASSED p2p\n', 0)
        self.assertTrue(before.valid)
        self.assertTrue(after.valid)
        self.assertIn('cross_attempt_origin_mismatch', grade_native_attempts(self.spec, (before, after)).issues)

    def test_invalid_configuration_and_nested_result_types_fail_closed(self):
        for updates in (dict(attempt_id='bad'), dict(environment_sha256='bad'),
                        dict(phase='baseline', repair_attempt=1), dict(repair_attempt=True),
                        dict(repair_attempt=3), dict(image='image:latest')):
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                replace(self.after, **updates)
        with self.assertRaises(ValueError):
            validate_native_attempt(self.spec, self.after,
                expected_identity=replace(self.after, row_sha256='8'*64), log='',
                exit_code=0, completed=True, cleanup_complete=True)
        before = self.attempt(self.before, 'FAILED f2p\nPASSED p2p\n', 1)
        after = self.attempt(self.after, 'PASSED f2p\nPASSED p2p\n', 0)
        for invalid in (replace(after, identity=None), replace(after, parsed=None)):
            self.assertFalse(grade_native_attempts(self.spec, (before, invalid)).resolved)

    def test_absent_p2p_roster_can_be_graded_without_inventing_cases(self):
        self.spec = replace(self.spec, pass_to_pass=())
        before = self.attempt(self.before, 'FAILED f2p\n', 1)
        after = self.attempt(self.after, 'PASSED f2p\n', 0)
        self.assertTrue(grade_native_attempts(self.spec, (before, after)).resolved)

    def test_reviewed_sympy18835_baseline_error_policy_admits_only_whitelisted_baseline_f2p(self):
        policy = REVIEWED_BASELINE_ERROR_POLICIES['sympy__sympy-18835']
        spec = replace(self.spec, instance_id=policy.task_id, repository='sympy/sympy',
                       version='1.6', row_sha256=policy.row_sha256, parser_id='sympy',
                       fail_to_pass=('test_uniq',), pass_to_pass=('test_ok',))
        self.assertEqual(reviewed_baseline_error_policy(spec), policy)
        self.assertIsNone(reviewed_baseline_error_policy(self.spec))
        before_id = replace(self.before, task_id=spec.instance_id, row_sha256=spec.row_sha256)
        after_id = replace(self.after, task_id=spec.instance_id, row_sha256=spec.row_sha256)

        # Without policy, ERROR baseline fails closed.
        rejected = validate_native_attempt(spec, before_id, expected_identity=before_id,
            log='test_uniq E\ntest_ok ok\n', exit_code=1, completed=True, cleanup_complete=True)
        self.assertFalse(rejected.valid)
        self.assertIn('non_binary_case_status', rejected.issues)

        # With reviewed policy, baseline ERROR on test_uniq is valid and resolves to gold PASS.
        before = validate_native_attempt(spec, before_id, expected_identity=before_id,
            log='test_uniq E\ntest_ok ok\n', exit_code=1, completed=True, cleanup_complete=True,
            baseline_error_policy=policy)
        after = validate_native_attempt(spec, after_id, expected_identity=after_id,
            log='test_uniq ok\ntest_ok ok\n', exit_code=0, completed=True, cleanup_complete=True,
            baseline_error_policy=policy)
        self.assertTrue(before.valid, before.issues)
        self.assertTrue(after.valid, after.issues)
        self.assertTrue(grade_native_attempts(spec, (before, after), baseline_error_policy=policy).resolved)

        # Without passing policy to grade_native_attempts, baseline ERROR still fails closed.
        self.assertFalse(grade_native_attempts(spec, (before, after)).resolved)

        # Post-phase ERROR is never admitted even with policy.
        post_error = validate_native_attempt(spec, after_id, expected_identity=after_id,
            log='test_uniq E\ntest_ok ok\n', exit_code=1, completed=True, cleanup_complete=True,
            baseline_error_policy=policy)
        self.assertFalse(post_error.valid)
        self.assertIn('non_binary_case_status', post_error.issues)

        # Baseline P2P ERROR is never admitted even with policy.
        p2p_error = validate_native_attempt(spec, before_id, expected_identity=before_id,
            log='test_uniq E\ntest_ok E\n', exit_code=1, completed=True, cleanup_complete=True,
            baseline_error_policy=policy)
        self.assertFalse(p2p_error.valid)
        self.assertIn('non_binary_case_status', p2p_error.issues)

        # Bounded regression repair chain still requires real regression and rejects non-regression repair.
        regressed = validate_native_attempt(spec, after_id, expected_identity=after_id,
            log='test_uniq F\ntest_ok F\n', exit_code=1, completed=True, cleanup_complete=True,
            baseline_error_policy=policy)
        repaired = validate_native_attempt(spec, replace(after_id, attempt_id='3'*32, repair_attempt=1, source_sha256='8'*64),
            expected_identity=replace(after_id, attempt_id='3'*32, repair_attempt=1, source_sha256='8'*64),
            log='test_uniq ok\ntest_ok ok\n', exit_code=0, completed=True, cleanup_complete=True,
            baseline_error_policy=policy)
        self.assertTrue(grade_native_attempts(spec, (before, regressed, repaired), baseline_error_policy=policy).resolved)

        unfixed = validate_native_attempt(spec, after_id, expected_identity=after_id,
            log='test_uniq F\ntest_ok ok\n', exit_code=1, completed=True, cleanup_complete=True,
            baseline_error_policy=policy)
        no_reg = grade_native_attempts(spec, (before, unfixed, repaired), baseline_error_policy=policy)
        self.assertFalse(no_reg.resolved)
        self.assertIn('repair_without_regression', no_reg.issues)

    def test_unreviewed_or_mismatched_baseline_error_policy_is_rejected(self):
        reviewed = REVIEWED_BASELINE_ERROR_POLICIES['sympy__sympy-18835']
        for bad_policy in (
            NativeBaselineErrorPolicy(self.spec.instance_id, self.spec.row_sha256, ('f2p',)),
            NativeBaselineErrorPolicy(reviewed.task_id, '9' * 64, reviewed.allowed_cases),
            NativeBaselineErrorPolicy(reviewed.task_id, reviewed.row_sha256, ('test_uniq', 'test_ok')),
            'not-a-policy',
        ):
            with self.subTest(bad_policy=bad_policy):
                with self.assertRaises(ValueError):
                    validate_native_attempt(self.spec, self.before, expected_identity=self.before,
                        log='ERROR f2p\nPASSED p2p\n', exit_code=1, completed=True, cleanup_complete=True,
                        baseline_error_policy=bad_policy)
        # Reviewed policy cannot be applied to a different task spec.
        with self.assertRaises(ValueError):
            validate_native_attempt(self.spec, self.before, expected_identity=self.before,
                log='ERROR f2p\nPASSED p2p\n', exit_code=1, completed=True, cleanup_complete=True,
                baseline_error_policy=reviewed)
        with self.assertRaises(ValueError):
            NativeBaselineErrorPolicy(reviewed.task_id, reviewed.row_sha256, ())


if __name__ == '__main__': unittest.main()
