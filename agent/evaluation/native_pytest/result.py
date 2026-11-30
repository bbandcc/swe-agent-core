"""Fixed Pytest guest claims: no resource creation or execution admission."""
import hashlib
from pathlib import PurePosixPath
import re
from agent.evaluation.native_pytest.candidate import PreparedPytestCandidate
from agent.evaluation.native_pytest.profile import check_deadline
from agent.workspace import has_single_regular_file_link


def validate_guest(prepared: PreparedPytestCandidate, guest: dict, *, execution_deadline: float) -> None:
    """Reconcile cooperative guest claims after material and parent gates.

    Actual FakeCollect class/code checks remain in the fixed guest process.
    This only compares its bounded data with the sealed candidate files.
    """
    check_deadline(execution_deadline)
    if type(prepared) is not PreparedPytestCandidate or type(guest) is not dict:
        raise ValueError('public_pytest_observation_required')
    if (guest.get('phase') != 'completed'
            or guest.get('candidate_import_verified') is not True
            or guest.get('cleanup_children') is not True
            or guest.get('source_unchanged') is not True
            or type(guest.get('remaining_namespace_pids')) is not list
            or guest['remaining_namespace_pids']
            or guest.get('candidate_sha256') != prepared.candidate_sha256
            or guest.get('environment_sha256') != prepared.environment_sha256
            or type(guest.get('exit_code')) is not int
            or type(guest.get('native_log')) is not str):
        raise ValueError('pytest_guest_incomplete')
    source = (prepared.inputs / 'candidate/src').resolve()
    check_deadline(execution_deadline)
    prefix = PurePosixPath('/tmp/work/src')
    for field in ('origin_before', 'origin_after'):
        check_deadline(execution_deadline)
        origins = guest.get(field)
        if (type(origins) is not dict or not 2 <= len(origins) <= 4096
                or not {'pytest', '_pytest'} <= origins.keys()):
            raise ValueError('pytest_origin_missing')
        for name, row in origins.items():
            check_deadline(execution_deadline)
            if (type(name) is not str
                    or not re.fullmatch(r'(?:pytest|_pytest)(?:\.[A-Za-z_][A-Za-z_0-9]*)*', name)
                    or type(row) is not dict or set(row) != {'path', 'sha256', 'origin_kind'}
                    or type(row['path']) is not str or type(row['sha256']) is not str):
                raise ValueError('pytest_origin_shape')
            path = PurePosixPath(row['path'])
            if (path.as_posix() != row['path'] or '\\' in row['path'] or '\0' in row['path']
                    or '..' in path.parts or not path.is_relative_to(prefix)):
                raise ValueError('pytest_origin_path')
            relative = path.relative_to(prefix).as_posix()
            local = source / relative
            resolved = local.resolve()
            check_deadline(execution_deadline)
            if not resolved.is_relative_to(source):
                raise ValueError('pytest_origin_bytes')
            regular = has_single_regular_file_link(local)
            check_deadline(execution_deadline)
            if not regular:
                raise ValueError('pytest_origin_bytes')
            data = local.read_bytes()
            check_deadline(execution_deadline)
            if hashlib.sha256(data).hexdigest() != row['sha256']:
                raise ValueError('pytest_origin_bytes')
            if name in ('pytest', '_pytest') and relative != name + '/__init__.py':
                raise ValueError('pytest_root_origin')
            if row['origin_kind'] != 'file' and not (name == 'pytest.collect'
                    and relative == 'pytest/collect.py'
                    and row['origin_kind'] == 'compat-proxy-defined-in-source'):
                raise ValueError('pytest_proxy_origin')
    check_deadline(execution_deadline)
