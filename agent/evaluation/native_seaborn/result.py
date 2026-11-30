"""Reconcile bounded cooperative claims with sealed Seaborn candidate bytes."""
from pathlib import PurePosixPath
import re
from agent.workspace import has_single_regular_file_link
from .candidate import PreparedSeabornCandidate
from .profile import PINS,check_deadline,sha


def _under(value,prefix):
    if type(value) is not str or '\\' in value or '\0' in value:
        raise ValueError('seaborn_origin_path')
    path=PurePosixPath(value)
    if path.as_posix()!=value or '..' in path.parts or not path.is_relative_to(prefix):
        raise ValueError('seaborn_origin_path')
    return path.relative_to(prefix).as_posix()


def validate_guest(prepared: PreparedSeabornCandidate,guest: dict,*,execution_deadline: float) -> None:
    check_deadline(execution_deadline)
    if type(prepared) is not PreparedSeabornCandidate or type(guest) is not dict:
        raise ValueError('public_seaborn_observation_required')
    if (guest.get('phase')!='completed' or guest.get('candidate_import_verified') is not True
            or guest.get('cleanup_children') is not True or guest.get('source_unchanged') is not True
            or type(guest.get('remaining_namespace_pids')) is not list or guest['remaining_namespace_pids']
            or guest.get('candidate_sha256')!=prepared.candidate_sha256
            or guest.get('environment_sha256')!=prepared.environment_sha256
            or type(guest.get('exit_code')) is not int or type(guest.get('native_log')) is not str
            or type(guest.get('numpy_abi')) is not int or guest['numpy_abi']!=16777225
            or guest.get('seaborn_version')!='0.12.1.dev0' or guest.get('matplotlib_backend')!='agg'
            or guest.get('image_dependencies')!=PINS):
        raise ValueError('seaborn_guest_incomplete')
    source=(prepared.inputs/'candidate/seaborn').resolve()
    for field in ('origin_before','origin_after'):
        origins=guest.get(field)
        if type(origins) is not dict or not 1<=len(origins)<=4096 or 'seaborn' not in origins:
            raise ValueError('seaborn_origin_missing')
        for name,row in origins.items():
            check_deadline(execution_deadline)
            if (type(name) is not str or not re.fullmatch(r'seaborn(?:\.[A-Za-z_][A-Za-z_0-9]*)*',name)
                    or type(row) is not dict or set(row)!={'path','sha256'} or type(row['sha256']) is not str):
                raise ValueError('seaborn_origin_shape')
            relative=_under(row['path'],PurePosixPath('/tmp/work/seaborn'))
            local=source/relative
            if not local.resolve().is_relative_to(source) or not has_single_regular_file_link(local):
                raise ValueError('seaborn_origin_bytes')
            check_deadline(execution_deadline);data=local.read_bytes();check_deadline(execution_deadline)
            if sha(data)!=row['sha256'] or name=='seaborn' and relative!='__init__.py':
                raise ValueError('seaborn_origin_bytes')
    numerical=guest.get('numerical_origins');names=('numpy','pandas','matplotlib','scipy')
    if type(numerical) is not dict or not set(names)<=numerical.keys() or len(numerical)>4096:
        raise ValueError('seaborn_numerical_origins')
    for name,path in numerical.items():
        check_deadline(execution_deadline)
        if type(name) is not str or not re.fullmatch(r'(?:numpy|pandas|matplotlib|scipy)(?:\.[A-Za-z_][A-Za-z_0-9]*)*',name):
            raise ValueError('seaborn_numerical_origins')
        _under(path,PurePosixPath('/opt/miniconda3/envs/testbed/lib/python3.9/site-packages'))
    check_deadline(execution_deadline)
