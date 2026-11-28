"""Fixed 516fa83e reporter semantics, exercised only through the public parser."""
import unittest

from agent.evaluation.native_log import parse_native_log
from agent.evaluation.native_result import NativeAttemptIdentity, validate_native_attempt
from agent.evaluation.native_task_spec import NativeEnvironmentRequirements, NativeTaskSpec

PATH = 'sympy/utilities/tests/test_iterables.py'


def full_log(token='E', *, detail=True):
    category = {'E': 'exceptions', 'F': 'failed'}[token]
    return (f'{PATH}[2]\ntest_a {token}\ntest_b ok [FAIL]\n'
        + (f'____ {PATH}:test_a ____\nTraceback text\n' if detail else '')
        + f'===== tests finished: 1 passed, 1 {category}, in 0.20 seconds =====\n')


class NativeSympyLogTests(unittest.TestCase):
    def test_exception_progress_and_same_origin_traceback_keep_error(self):
        parsed = parse_native_log('sympy', full_log(), ('test_a', 'test_b'))
        self.assertTrue(parsed.complete, parsed)
        self.assertFalse(parsed.strict_passed)
        self.assertEqual(parsed.cases, (('test_a', 'ERROR'), ('test_b', 'PASSED')))
        self.assertEqual(parsed.case_origins, (('test_a', PATH+':test_a'), ('test_b', PATH+':test_b')))

    def test_assertion_failure_progress_and_traceback_remain_failed(self):
        parsed = parse_native_log('sympy', full_log('F'), ('test_a', 'test_b'))
        self.assertTrue(parsed.complete, parsed)
        self.assertEqual(parsed.cases, (('test_a', 'FAILED'), ('test_b', 'PASSED')))

    def test_file_fail_verdict_does_not_change_final_ok_member(self):
        parsed = parse_native_log('sympy', full_log('F'), ('test_b',))
        self.assertFalse(parsed.complete)  # The unrequested failure cannot disappear.
        self.assertIn('unexpected_failure', parsed.issues)
        self.assertEqual(parsed.cases, (('test_b', 'PASSED'),))

    def test_same_case_progress_duplicate_or_conflict_is_rejected(self):
        for repeated in ('test_a E', 'test_a F', 'test_a ok'):
            with self.subTest(repeated=repeated):
                text = full_log().replace('test_a E\n', 'test_a E\n'+repeated+'\n')
                self.assertFalse(parse_native_log('sympy', text, ('test_a','test_b')).complete)

    def test_traceback_cannot_override_pass_skip_or_unknown_origin(self):
        for text in (
            full_log().replace('test_a E', 'test_a ok'),
            full_log().replace('test_a E', 'test_a SKIP'),
            full_log().replace(f'____ {PATH}:test_a ____', '____ other.py:test_a ____'),
            full_log().replace(f'____ {PATH}:test_a ____', f'____ {PATH}:test_unknown ____'),
            full_log().replace('test_a E\n', ''),
        ):
            with self.subTest(text=text):
                self.assertFalse(parse_native_log('sympy', text, ('test_a','test_b')).complete)

    def test_repeated_traceback_and_aliased_files_are_rejected(self):
        text = full_log()+f'____ {PATH}:test_a ____\n'
        self.assertFalse(parse_native_log('sympy', text, ('test_a','test_b')).complete)
        text = ('a.py[1]\ntest_a ok [OK]\nb.py[1]\ntest_a ok [OK]\n'
            '===== tests finished: 2 passed, in 0.20 seconds =====\n')
        parsed = parse_native_log('sympy', text, ('test_a',))
        self.assertFalse(parsed.complete)
        self.assertIn('aliased_case', parsed.issues)

    def test_complete_file_and_global_summary_counts_must_match(self):
        for text in (
            full_log().replace('[2]', '[3]'),
            full_log().replace('[FAIL]', '[OK]'),
            full_log().replace('1 passed', '2 passed'),
            full_log().replace('1 exceptions', '1 failed'),
            full_log().replace('1 passed, 1 exceptions,', '1 passed, 1 passed, 1 exceptions,'),
            full_log().split('===== tests finished:')[0],
            full_log().replace(' [FAIL]', ''),
            full_log()+ '===== tests finished: 1 passed, 1 exceptions, in 0.20 seconds =====\n',
        ):
            with self.subTest(text=text):
                self.assertFalse(parse_native_log('sympy', text, ('test_a','test_b')).complete)

    def test_wrapped_summary_and_native_expected_outcome_tokens_are_counted(self):
        text = ('a.py[4]\ntest_a ok\ntest_xfail f\ntest_xpass X\ntest_b ok [OK]\n'
            ' tests finished: 2 passed, 1 expected to fail, \n'
            '1 expected to fail but passed, in 0.20 seconds \n')
        parsed = parse_native_log('sympy', text, ('test_a','test_b'))
        self.assertTrue(parsed.strict_passed, parsed)
        self.assertEqual(parsed.cases, (('test_a','PASSED'),('test_b','PASSED')))

    def test_bare_legacy_fixture_and_no_traceback_failure_remain_supported(self):
        self.assertTrue(parse_native_log('sympy','test_a ok\n',('test_a',)).strict_passed)
        parsed = parse_native_log('sympy', full_log('F',detail=False), ('test_a','test_b'))
        self.assertTrue(parsed.complete, parsed)
        self.assertFalse(parsed.strict_passed)

    def test_structured_events_cannot_escape_their_file_or_final_summary(self):
        text = ('test_outside ok\na.py[1]\ntest_a ok [OK]\n'
            '===== tests finished: 2 passed, in 0.20 seconds =====\n')
        self.assertFalse(parse_native_log('sympy', text, ('test_a',)).complete)
        text = ('===== tests finished: 1 passed, in 0.20 seconds =====\n'
            'a.py[1]\ntest_a ok [OK]\n')
        self.assertFalse(parse_native_log('sympy', text, ('test_a',)).complete)

    def test_readable_exception_still_fails_existing_binary_attempt_contract(self):
        spec = NativeTaskSpec('sympy__sympy-18835', 'sympy/sympy', '1.6', '0'*40,
            'a'*64, '1'*40, NativeEnvironmentRequirements('3.9','testbed',(),(),()),
            ('bin/test',), (), 'sympy', (PATH,), (PATH,), '2'*64, ('test_a',), ('test_b',))
        identity = NativeAttemptIdentity(spec.instance_id, spec.row_sha256,
            'swebench/image@sha256:'+'b'*64, 'c'*64, 'd'*64, '1'*32, 'baseline', 0)
        error = validate_native_attempt(spec, identity, expected_identity=identity,
            log=full_log(), exit_code=1, completed=True, cleanup_complete=True)
        self.assertTrue(error.parsed.complete)
        self.assertFalse(error.valid)
        self.assertIn('non_binary_case_status', error.issues)
        failed = validate_native_attempt(spec, identity, expected_identity=identity,
            log=full_log('F'), exit_code=1, completed=True, cleanup_complete=True)
        self.assertTrue(failed.valid)


if __name__ == '__main__':unittest.main()
