"""Reconcile bounded native evidence with the fixed candidate and materials."""
import json
from pathlib import PurePosixPath
import re
from agent.evaluation.native_log import parse_native_log
from agent.workspace import has_single_regular_file_link
from .profile import MATERIAL_MANIFEST,check_deadline,encoded,sha
from .runtime import ABI_CHECKS,LIMIT,VERSIONS
from .cases import FILES,summarize

# Fixed public collection contract from the original author control. These are
# identities only: a new candidate must supply its own complete run evidence.
CONTRACT = {
    'ids':(1853,'d2310ab1e86854ffb253ecccc92b59dbe54f739f89fa68716dafbf2b88084508'),
    'skips':(17,'c4a5c55efb11a6a3af300e84f5f304485b15a641e39f4327438a13bf6a6d180d'),
    'xfails':(74,'04bd4b8c2658f8eda67d334a43390f6e236e72ac87bd699c2adedeb2ee445c1a'),
    'xpasses':(25,'7bfbd15f9d2002ce722802975cf657d054b11bab9e3a7497427838aff8a3a95a')}
PATCHED_TESTS = dict(zip(FILES,(
    '59e2f43c502f5f7449ba6a56174514213d2bac1b32404b176a30964f5c9630c8',
    '974182a79acfa83c717f38385a37ecd026358999d7b3d76808bba2869582c46b',
    '4c7b96a993d25773716a6496c536ed07df10f006fa7e520eebb947143892f672',
    '0386e345cd63b2eb1750d4f8760d9f80c43a8b5fda836fb66d6f0d8c56cb421c')))


def _startup(value):
    return (type(value) is dict and set(value)=={'isolated','no_site'}
            and all(v is True for v in value.values()))


def _origins(prepared, origins, manifest, end):
    required={'xarray','dask','distributed','tornado','bokeh','pandas','numpy','scipy','pytest','_pytest'}
    if type(origins) is not dict or not required<=origins.keys() or len(origins)>8192:
        raise ValueError('xarray_origin_missing')
    checked={}
    for name,row in origins.items():
        check_deadline(end)
        if (type(name) is not str or not re.fullmatch(r'(?:'+ '|'.join(sorted(required))+r')(?:\.[A-Za-z_][A-Za-z_0-9]*)*',name)
                or type(row) is not dict or set(row)!={'path','sha256'}
                or type(row['path']) is not str or type(row['sha256']) is not str
                or not re.fullmatch('[a-f0-9]{64}',row['sha256'])):
            raise ValueError('xarray_origin_schema')
        package=name.split('.')[0];value=row['path'];path=PurePosixPath(value)
        if '\\' in value or '\0' in value or path.as_posix()!=value or '..' in path.parts:
            raise ValueError('xarray_origin_path')
        folder='binary' if package=='pandas' else 'deps'
        prefix=PurePosixPath('/work/candidate' if package=='xarray' else '/materials/'+folder)
        if package in ('numpy','scipy','pytest','_pytest'):
            prefix=PurePosixPath('/opt/miniconda3/envs/testbed/lib/python3.10/site-packages')
        if not path.is_relative_to(prefix):raise ValueError('xarray_origin_path')
        relative=path.relative_to(prefix).as_posix()
        if not relative.startswith(package+'/') and relative!=package+'.py':
            raise ValueError('xarray_origin_package')
        if package in ('numpy','scipy','pytest','_pytest'):continue  # pinned immutable image
        if package=='xarray':
            local=prepared.inputs/'candidate'/relative
            if relative in PATCHED_TESTS:expected=PATCHED_TESTS[relative]
            elif local.is_file():
                if not has_single_regular_file_link(local):raise ValueError('xarray_origin_file')
                expected=sha(local.read_bytes());check_deadline(end)
            else:expected=manifest['source'].get(relative)
        else:expected=manifest[folder].get(relative)
        if expected!=row['sha256']:raise ValueError('xarray_origin_bytes')
        if package!='xarray':
            local=prepared.materials/folder/relative
            if str(local) not in checked:
                if not has_single_regular_file_link(local) or sha(local.read_bytes())!=expected:
                    raise ValueError('xarray_material_origin_bytes')
                checked[str(local)]=True;check_deadline(end)
        if name==package and relative!=package+'/__init__.py':raise ValueError('xarray_root_origin')


def validate_guest(prepared, guest, *, execution_deadline):
    from .execution import PreparedXarrayExecution
    end=execution_deadline;check_deadline(end)
    if type(prepared) is not PreparedXarrayExecution or type(guest) is not dict:
        raise ValueError('public_xarray_execution_required')
    if end>prepared.execution_deadline:raise ValueError('original_xarray_deadline_not_extensible')
    if (guest.get('phase')!='completed' or any(guest.get(n) is not True for n in
            ('candidate_import_verified','cleanup_children','source_unchanged'))
            or guest.get('remaining_namespace_pids')!=[] or type(guest.get('remaining_namespace_pids')) is not list
            or guest.get('candidate_sha256')!=prepared.candidate_sha256
            or guest.get('environment_sha256')!=prepared.environment_sha256
            or not _startup(guest.get('startup'))
            or type(guest.get('exit_code')) is not int or guest['exit_code'] not in (0,1)
            or any(type(guest.get(n)) is not str or len(guest[n].encode('utf-8'))>LIMIT for n in ('native_log','native_stderr'))):
        raise ValueError('xarray_guest_incomplete')
    observation=guest.get('observation')
    if (type(observation) is not dict or observation.get('native_tests_run') is not True
            or observation.get('test_argv')!=['pytest','-rA',*FILES]
            or type(observation.get('exit_code')) is not int or observation['exit_code']!=guest['exit_code']
            or observation.get('bad_origins')!=[] or observation.get('versions')!=VERSIONS
            or type(observation.get('numpy_abi')) is not int or observation['numpy_abi']!=16777225
            or not _startup(observation.get('startup'))
            or type(observation.get('abi_checks')) is not dict or set(observation['abi_checks'])!=set(ABI_CHECKS)
            or any(v is not True for v in observation['abi_checks'].values())):
        raise ValueError('xarray_observation_incomplete')
    ids=observation.get('ids');summary=summarize(ids,observation.get('reports'))
    for key,(count,digest) in CONTRACT.items():
        values=ids if key=='ids' else summary[key]
        if len(values)!=count or sha(encoded(sorted(values)))!=digest:
            raise ValueError('xarray_case_contract_'+key)
    cases=summary['cases'];f2p=set(prepared.task.fail_to_pass);p2p=set(prepared.task.pass_to_pass)
    required=f2p|p2p
    if (len(f2p)!=1 or len(p2p)!=1689 or not required<=cases.keys()
            or any(cases[n] not in ('PASSED','FAILED') for n in required)
            or any(status=='ERROR' or status=='FAILED' and node not in required
                   for node,status in cases.items())
            or guest['exit_code']!=int(any(v=='FAILED' for v in cases.values()))):
        raise ValueError('xarray_case_outcomes')
    parsed=parse_native_log('pytest',guest['native_log'],tuple(ids))
    if parsed.issues!=('missing_case',) or any(dict(parsed.cases)[node]!=('MISSING' if status=='SKIPPED' else status)
                                             for node,status in cases.items()):
        raise ValueError('xarray_native_phase_mismatch')
    data=(prepared.materials/'manifest.json').read_bytes();check_deadline(end)
    if sha(data)!=MATERIAL_MANIFEST:raise ValueError('xarray_material_manifest')
    manifest=json.loads(data)
    for field in ('origins_before','origins'):
        _origins(prepared,observation.get(field),manifest,end)
    check_deadline(end)
