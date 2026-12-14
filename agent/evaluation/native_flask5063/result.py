"""Validate the exact guest report and physical case roster for Flask 5063."""
import json

from agent.evaluation.native_log import ANSI, MAX_LOG_BYTES, parse_native_log
from agent.evaluation.native_source_view import check_deadline

from .candidate import member_spec
from .runtime import DEPENDENCIES, digest


def validate_guest(prepared, result, *, execution_deadline):
    check_deadline(execution_deadline)
    spec = member_spec(prepared.task)
    cases = spec.fail_to_pass + spec.pass_to_pass
    log = result.get('native_log')
    exit_code = result.get('exit_code')
    if (type(log) is not str or len(log.encode('utf-8')) > MAX_LOG_BYTES
            or type(exit_code) is not int or exit_code not in (0, 1) or result.get('native_stderr') != ''):
        raise ValueError('Incomplete Flask native result')
    expected_edits = json.loads((prepared.inputs / 'candidate.json').read_bytes())
    origin = prepared.directory / 'sealed/src/flask/__init__.py'
    if (result.get('dependencies') != DEPENDENCIES
            or result.get('edits') != {edit['path']: edit['after'] for edit in expected_edits}
            or result.get('origin') != {'path': '/tmp/work/src/flask/__init__.py',
                                        'sha256': digest(origin.read_bytes()), 'pytest_version': DEPENDENCIES['pytest']}):
        raise ValueError('Flask candidate origin or dependencies changed')
    parsed = parse_native_log(spec.parser_id, log, cases)
    seen = set()
    for line in ANSI.sub('', log).splitlines():
        check_deadline(execution_deadline)
        heading = line.strip().split(maxsplit=1)
        if not heading or heading[0] not in ('PASSED', 'FAILED', 'ERROR', 'SKIPPED', 'XFAIL', 'XPASS'):
            continue
        one = parse_native_log(spec.parser_id, line, cases)
        if len(one.case_origins) != 1 or one.case_origins[0][0] in seen:
            raise ValueError('Unexpected or duplicate Flask native case')
        seen.add(one.case_origins[0][0])
    if (not parsed.complete or seen != set(cases) or any(status not in ('PASSED', 'FAILED') for _, status in parsed.cases)
            or exit_code != int(not parsed.strict_passed)):
        raise ValueError('Flask native case results are incomplete')
