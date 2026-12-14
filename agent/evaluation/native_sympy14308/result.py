"""Check the legacy SymPy guest's case roster and exact editable inputs."""
import json

from agent.evaluation.native_log import parse_native_log
from agent.evaluation.native_source_view import check_deadline


def validate_guest(prepared, result, *, execution_deadline):
    check_deadline(execution_deadline)
    config = json.loads((prepared.inputs/'config.json').read_bytes())
    edits = json.loads((prepared.inputs/'candidate.json').read_bytes())
    if (result.get('native_stderr') != '' or result.get('edits') != {edit['path']: edit['after'] for edit in edits}
            or result.get('origin') != {'path':'/tmp/work/sympy/__init__.py','sha256':config['origin_sha256']}):
        raise ValueError('SymPy observation does not match the fixed candidate and import')
    spec = prepared.task
    roster = spec.fail_to_pass + spec.pass_to_pass
    parsed = parse_native_log(spec.parser_id, result['native_log'], roster)
    if (not parsed.complete or len(parsed.cases) != 115 or any(status not in ('PASSED','FAILED') for _,status in parsed.cases)
            or type(result['exit_code']) is not int or result['exit_code'] != int(not parsed.strict_passed)):
        raise ValueError('Incomplete SymPy native roster')
    check_deadline(execution_deadline)
