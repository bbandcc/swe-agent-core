"""Closed NoTLS container leases and independent cleanup, never task resumption."""
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid
from agent.workspace import has_single_regular_file_link

from .native_nontls_profile import FLASK4045, SEALABLE_NOTLS_PROFILES, XARRAY4493, canonical_pins

_TERMINAL_SEAL_PROFILES = SEALABLE_NOTLS_PROFILES
_TERMINAL_SEAL_AUTHORITY = object()
_XARRAY_TERMINAL_SEALED = object()


def _profile(lease, pins):
    canonical_pins(pins)
    if lease.get('task_id') != pins.task_id or lease.get('image') != pins.image:
        raise ValueError('lease_profile_mismatch')


def _persist(lease, pins):
    # Resolve the public Flask seam per operation, including patches after enter.
    if pins is FLASK4045:
        from .native_flask import ownership
        ownership.save_lease(lease)
    else:
        save_lease(lease, pins=pins)


def _command(pins, *args, timeout):
    if pins is FLASK4045:
        from .native_flask import ownership
        return ownership.command(*args, timeout=timeout)
    return command(*args, timeout=timeout)



def command(*args,timeout=10):
    return subprocess.run(['docker',*args],stdin=subprocess.DEVNULL,capture_output=True,
        shell=False,timeout=timeout)


def ordinary(path,*,pins):
    pins=canonical_pins(pins)
    root=Path(path).absolute()
    if any(p.is_symlink() or p.is_junction() for p in (root,*root.parents)):
        raise ValueError(f'linked_{pins.key}_control_path')
    return root.resolve()


@contextmanager
def _lock(path,create=False):
    if not create and not has_single_regular_file_link(path):raise ValueError('missing_owner_lock')
    with path.open('x+b' if create else 'r+b') as stream:
        if create:stream.write(b'1');stream.flush();os.fsync(stream.fileno())
        held=False
        try:
            stream.seek(0)
            if os.name=='nt':
                import msvcrt
                try:msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
                except OSError:raise BlockingIOError('owner_active') from None
            else:
                import fcntl
                fcntl.flock(stream.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
            held=True;yield
        finally:
            if held:
                stream.seek(0)
                if os.name=='nt':msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
                else:fcntl.flock(stream.fileno(),fcntl.LOCK_UN)


def save_lease(lease,*,pins):
    """Flush intent before an RPC; partial writes make recovery UNKNOWN."""
    _profile(lease,pins)
    path=ordinary(lease['directory'],pins=pins)/'lease.json'
    if path.exists() and not has_single_regular_file_link(path):raise ValueError('unsafe_lease_journal')
    with path.open('w' if path.exists() else 'x',encoding='utf-8') as stream:
        json.dump({k:v for k,v in lease.items() if not k.startswith('_')},stream,sort_keys=True)
        stream.flush();os.fsync(stream.fileno())


def _read(directory,pins):
    path=directory/'lease.json'
    if not has_single_regular_file_link(path) or path.stat().st_size>65536:raise ValueError('invalid_lease')
    value=json.loads(path.read_text(encoding='utf-8'));rows=value.get('containers')
    if 'schema_version' in value or 'material_transport' in value:
        from .native_xarray4493.material_volume import validate_transport
        if pins is not XARRAY4493 or not validate_transport(value):raise ValueError('invalid_material_transport_schema')
    if (value.get('task_id')!=pins.task_id or value.get('image')!=pins.image
            or ordinary(value.get('directory',''),pins=pins)!=directory
            or not re.fullmatch('[a-f0-9]{32}',value.get('owner',''))
            or any(type(value.get(k)) is not bool for k in ('creation_unknown','creation_in_flight','closed','cleanup_complete'))
            or any(type(value.get(k)) not in (int,float) or not math.isfinite(value[k]) for k in ('deadline','cleanup_deadline'))
            or not value['deadline']<value['cleanup_deadline'] or type(rows) is not list or len(rows)>4):
        raise ValueError('invalid_lease')
    names=[];ids=[]
    for row in rows:
        name=row.get('name');names.append(name)
        if row.get('id') is not None:ids.append(row['id'])
        if (type(name) is not str or not re.fullmatch(re.escape(pins.name_prefix)+'[a-f0-9]{32}',name)
                or not re.fullmatch('sha256:[a-f0-9]{64}',row.get('image_id',''))
                or type(row.get('removed')) is not bool or type(row.get('inputs')) is not str
                or not ordinary(row['inputs'],pins=pins).is_relative_to(directory)
                or (row.get('id') is not None and not re.fullmatch('[a-f0-9]{64}',row['id']))
                or (row.get('id') is None and (row.get('removed') or not (value['creation_unknown'] or value['creation_in_flight'])))
                or (row.get('id') is not None and (type(row.get('created_at')) is not str or not 1<=len(row['created_at'])<=128))):
            raise ValueError('invalid_lease')
    if len(set(names))!=len(names) or len(set(ids))!=len(ids):raise ValueError('invalid_lease')
    if 'terminal_seal' in value:
        expected=_terminal_seal_record(value)
        record=value['terminal_seal']
        if (not any(pins is profile for profile in _TERMINAL_SEAL_PROFILES)
                or type(record) is not dict or record!=expected
                or set(record)!=set(expected) or any(type(record[k]) is not type(v) for k,v in expected.items())
                or value['closed'] is not True or value['cleanup_complete'] is not True
                or value['creation_unknown'] or value['creation_in_flight']
                or any(row['removed'] is not True for row in rows)):
            raise ValueError('invalid_terminal_seal')
    return value


def _terminal_seal_record(lease):
    rows=json.dumps(lease['containers'],sort_keys=True,separators=(',',':')).encode()
    record={'version':1,'owner':lease['owner'],'cleanup_deadline':lease['cleanup_deadline'],
            'containers_sha256':hashlib.sha256(rows).hexdigest()}
    if 'material_transport' in lease:
        record.update(version=2,material_transport_sha256=hashlib.sha256(json.dumps(
            lease['material_transport'],sort_keys=True,separators=(',',':')).encode()).hexdigest())
    return record


def seal_terminal(lease,*,pins,cleanup_deadline,token):
    """Seal an active reviewed owner's cleanup before graph END; never renew execution.

    Only this operation creates the code-owned in-memory authority token. A loaded
    journal or ordinary cleanup boolean cannot make a live owner's finally skip cleanup.
    """
    if not any(pins is profile for profile in _TERMINAL_SEAL_PROFILES):
        raise ValueError('terminal_seal_profile_required')
    _profile(lease,pins)
    if (type(token) is not object or lease.get('_pins') is not pins or lease.get('_active') is not True
            or lease.get('_deadlines')!=(lease.get('deadline'),lease.get('cleanup_deadline'))
            or cleanup_deadline!=lease['_deadlines'][1]):
        raise ValueError(f'original_active_{pins.key}_owner_required')
    if lease.get('_terminal_seal_authority') is _TERMINAL_SEAL_AUTHORITY or lease.get('_terminal_seal_token') is not None:
        if not terminal_owner_is_sealed(lease,pins=pins,token=token):
            raise ValueError('terminal_seal_identity_changed')
        return dict(lease['_terminal_seal_report'])
    if time.monotonic()>=cleanup_deadline:
        raise ValueError('original_cleanup_deadline_exhausted')
    report=_cleanup(lease,cleanup_deadline,pins,final=True)
    if report['status']!='CLEANED' or report['cleanup_complete'] is not True:
        return report
    lease['terminal_seal']=_terminal_seal_record(lease)
    try:_persist(lease,pins)
    except BaseException:
        lease.pop('terminal_seal',None)
        raise
    lease['_terminal_seal_report']=dict(report)
    lease['_terminal_seal_record']=dict(lease['terminal_seal'])
    lease['_terminal_seal_deadlines']=lease['_deadlines']
    lease['_terminal_seal_token']=token
    lease['_terminal_seal_authority']=_TERMINAL_SEAL_AUTHORITY
    return report


def terminal_owner_is_sealed(lease,*,pins,token=None):
    """Check the code-owned terminal seal, not a loaded journal's ordinary cleanup bool."""
    containers=lease.get('containers')
    return (any(pins is profile for profile in _TERMINAL_SEAL_PROFILES)
        and lease.get('_pins') is pins
        and lease.get('_terminal_seal_authority') is _TERMINAL_SEAL_AUTHORITY
        and type(lease.get('_terminal_seal_token')) is object
        and (token is None or lease.get('_terminal_seal_token') is token)
        and type(containers) is list
        and lease.get('terminal_seal')==_terminal_seal_record(lease)
        and lease.get('terminal_seal')==lease.get('_terminal_seal_record')
        and lease.get('_deadlines')==lease.get('_terminal_seal_deadlines')
        and lease.get('_deadlines')==(lease.get('deadline'),lease.get('cleanup_deadline'))
        and lease.get('closed') is True and lease.get('cleanup_complete') is True
        and lease.get('creation_unknown') is False and lease.get('creation_in_flight') is False
        and all(row.get('removed') is True for row in containers))


def sealed_container_count(lease, *, directory, pins, owner, deadlines, token) -> int | None:
    """Read the locked, sealed terminal journal and return its recorded container count."""
    if pins is XARRAY4493:
        token = _XARRAY_TERMINAL_SEALED
    try:
        directory = ordinary(directory, pins=pins)
        with _lock(directory / 'lease-owner.lock'):
            persisted = _read(directory, pins)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None
    if not (token is not None and lease.get('_active') is False
            and terminal_owner_is_sealed(lease, pins=pins, token=token)
            and persisted.get('terminal_seal') == lease['terminal_seal']
            and persisted['terminal_seal']['owner'] == persisted['owner'] == lease['owner'] == owner
            and persisted['closed'] is True
            and persisted['cleanup_complete'] is True
            and persisted['creation_in_flight'] is False
            and persisted['creation_unknown'] is False
            and all(row.get('removed') is True for row in persisted['containers'])
            and (persisted['deadline'], persisted['cleanup_deadline']) == lease['_deadlines'] == deadlines):
        return None
    return len(persisted['containers'])


def terminal_journal_matches(lease, *, directory, pins, owner, deadlines, token):
    """Read the final journal under lock and bind it to the original runner."""
    return sealed_container_count(
        lease, directory=directory, pins=pins, owner=owner, deadlines=deadlines, token=token,
    ) is not None


def seal_xarray4493(lease):
    """Seal this active owner's cleanup before graph END; never renew execution.

    Only this operation creates the in-memory token. A loaded journal or ordinary
    cleanup boolean cannot make a live owner's finally skip its cleanup.
    """
    _profile(lease,XARRAY4493)
    if (lease.get('_pins') is not XARRAY4493 or lease.get('_active') is not True
            or lease.get('_deadlines')!=(lease.get('deadline'),lease.get('cleanup_deadline'))):
        raise ValueError('original_active_xarray_owner_required')
    return seal_terminal(lease,pins=XARRAY4493,cleanup_deadline=lease['_deadlines'][1],token=_XARRAY_TERMINAL_SEALED)


def xarray4493_owner_is_sealed(lease):
    """Check the code-owned seal, not a loaded journal's ordinary cleanup bool."""
    return terminal_owner_is_sealed(lease,pins=XARRAY4493,token=_XARRAY_TERMINAL_SEALED)


def begin_container(lease,name,inputs,image_id,*,pins):
    _profile(lease,pins)
    if 'material_transport' in lease:
        from .native_xarray4493.material_volume import validate_transport
        if (pins is not XARRAY4493 or not validate_transport(lease)
                or lease['material_transport']['phase']!='READY'
                or any(not row['removed'] for row in lease['containers'])):
            raise ValueError('ready_materials_and_serial_guest_required')
    if (not lease.get('_active') or lease.get('_pins') is not pins or lease['closed'] or lease['creation_unknown'] or lease['creation_in_flight']
            or lease.get('_deadlines')!=(lease['deadline'],lease['cleanup_deadline'])
            or time.monotonic()>=lease['deadline'] or len(lease['containers'])>=4
            or not re.fullmatch(re.escape(pins.name_prefix)+'[a-f0-9]{32}',name)
            or any(row['name']==name for row in lease['containers'])
            or not re.fullmatch('sha256:[a-f0-9]{64}',image_id)):
        raise ValueError(f'{pins.key}_creation_not_permitted')
    if not ordinary(inputs,pins=pins).is_relative_to(ordinary(lease['directory'],pins=pins)):raise ValueError(f'owned_{pins.key}_inputs_required')
    lease['containers'].append({'name':name,'id':None,'created_at':None,'image_id':image_id,
        'inputs':str(ordinary(inputs,pins=pins)),'removed':False})
    lease['creation_in_flight']=True;lease['cleanup_complete']=False;_persist(lease,pins)


def confirm_container(lease,name,value,*,pins):
    _profile(lease,pins)
    row=next(r for r in lease['containers'] if r['name']==name)
    if (not lease.get('_active') or lease.get('_pins') is not pins or not lease['creation_in_flight'] or row['id'] is not None
            or not re.fullmatch('[a-f0-9]{64}',value.get('Id',''))
            or value.get('Name')!='/'+name or value.get('Image')!=row['image_id']
            or value['Config']['Image']!=pins.image
            or value['Config']['Labels']!={'org.opencontainers.image.version':'22.04',pins.label:lease['owner']}
            or type(value.get('Created')) is not str or not 1<=len(value['Created'])<=128):
        raise ValueError(f'{pins.key}_creation_identity_unknown')
    row.update(id=value['Id'],created_at=value['Created'])
    lease['creation_in_flight']=False;_persist(lease,pins)


def _cleanup(lease,deadline,pins,*,final=True):
    _profile(lease,pins)
    report={'status':'UNKNOWN','cleanup_complete':False,'restart_permitted':False,'removed':[],'issues':[]}
    def docker(*args):
        remaining=deadline-time.monotonic()
        if remaining<=0:raise ValueError('cleanup_deadline')
        result=_command(pins,*args,timeout=min(10,remaining))
        if result.returncode or len(result.stdout)>262144 or len(result.stderr)>65536:raise ValueError('cleanup_rpc_failed')
        return result.stdout
    try:
        if lease['creation_unknown'] or lease['creation_in_flight']:
            report['issues'].append('creation_rpc_outcome_unknown')
        for row in lease['containers']:
            if row['id'] is None or row['removed']:continue
            present=docker('container','ls','--all','--filter','id='+row['id'],'--format','{{.ID}}').strip()
            if not present:row['removed']=True;continue
            value=json.loads(docker('inspect',row['id']))[0]
            if (value.get('Id')!=row['id'] or value.get('Name')!='/'+row['name']
                    or value.get('Image')!=row['image_id'] or value.get('Created')!=row['created_at']
                    or value['Config']['Image']!=pins.image
                    or value['Config']['Labels']!={'org.opencontainers.image.version':'22.04',pins.label:lease['owner']}):
                raise ValueError('cleanup_identity_unknown')
            docker('rm','--force',row['id'])
            if docker('container','ls','--all','--filter','id='+row['id'],'--format','{{.ID}}').strip():
                raise ValueError('removal_not_confirmed')
            row['removed']=True;report['removed'].append(row['id'])
        if not report['issues']:
            report['case_cleanup_complete']=True
            if 'material_transport' in lease:
                from .native_xarray4493.material_volume import cleanup_material_volume
                if final:cleanup_material_volume(lease,deadline=deadline)
                else:report['material_volume_retained']=True
            if not report.get('material_volume_retained'):report.update(status='CLEANED',cleanup_complete=True)
            else:report['status']='RETAINED'
    except Exception as error:report['issues'].append(str(error)[:120] if isinstance(error,ValueError) else type(error).__name__)
    # Cleanup may later succeed, but it cannot restore an owner's spent authority.
    failed=not report['cleanup_complete'] and not report.get('material_volume_retained')
    lease.update(closed=lease['closed'] or final or failed,cleanup_complete=report['cleanup_complete'])
    if lease['creation_in_flight']:lease['creation_unknown']=True
    _persist(lease,pins)
    return report


def cleanup(lease,*,pins,final=False,deadline=None):
    """Clean confirmed case resources while the caller still holds the owner lock."""
    _profile(lease,pins)
    if not lease.get('_active') or lease.get('_pins') is not pins:raise ValueError(f'live_{pins.key}_owner_required')
    if any(pins is profile for profile in _TERMINAL_SEAL_PROFILES) and lease.get('_terminal_seal_authority') is _TERMINAL_SEAL_AUTHORITY:
        if not terminal_owner_is_sealed(lease,pins=pins):raise ValueError('terminal_seal_identity_changed')
        return dict(lease['_terminal_seal_report'])
    end=lease['_deadlines'][1]
    return _cleanup(lease,min(end,deadline) if deadline is not None else end,pins,final=final)


@contextmanager
def lease_owner(directory,*,pins,timeout_seconds=300,execution_deadline=None):
    pins=canonical_pins(pins)
    if type(timeout_seconds) not in (int,float) or not math.isfinite(timeout_seconds) or not 20<=timeout_seconds<=pins.lease_limit_seconds:
        raise ValueError(f'bounded_{pins.key}_deadline_required')
    if pins is XARRAY4493:
        now=time.monotonic()
        if (type(execution_deadline) not in (int,float) or not math.isfinite(execution_deadline)
                or not now < execution_deadline <= now + pins.lease_limit_seconds):
            raise ValueError('original_xarray4493_deadline_required')
    elif execution_deadline is not None:
        raise ValueError('legacy_owner_deadline_not_configurable')
    directory=ordinary(directory,pins=pins);directory.mkdir(exist_ok=False)
    with _lock(directory/'lease-owner.lock',create=True):
        end=execution_deadline+15 if pins is XARRAY4493 else time.monotonic()+timeout_seconds
        lease={'directory':str(directory),'task_id':pins.task_id,'image':pins.image,'owner':uuid.uuid4().hex,
            'deadline':execution_deadline if pins is XARRAY4493 else end-15,'cleanup_deadline':end,'containers':[],'closed':False,
            'creation_unknown':False,'creation_in_flight':False,'cleanup_complete':False,'_active':True,'_pins':pins}
        lease['_deadlines']=(lease['deadline'],lease['cleanup_deadline'])
        _persist(lease,pins)
        try:yield lease
        finally:
            fault=sys.exc_info()
            sealed_profile=any(pins is profile for profile in _TERMINAL_SEAL_PROFILES)
            try:
                if sealed_profile and lease.get('_terminal_seal_authority') is _TERMINAL_SEAL_AUTHORITY:
                    if not terminal_owner_is_sealed(lease,pins=pins):raise ValueError('terminal_seal_identity_changed')
                else:
                    _cleanup(lease,lease['_deadlines'][1],pins)
            except BaseException as cleanup_error:
                if sealed_profile and fault[0] is not None:
                    raise fault[1].with_traceback(fault[2]) from cleanup_error
                raise
            finally:lease['_active']=False


def recovery_confirmed(report):
    """No restart authority, no pending issues, and confirmed cleanup are all required."""
    return (type(report) is dict and report.get("status") == "CLEANED"
            and report.get("cleanup_complete") is True and report.get("restart_permitted") is False
            and report.get("issues") == [])


def recover(directory,*,pins,timeout_seconds=30,expected_terminal_seal=None):
    """A fresh cleanup horizon never renews execution or grants replay."""
    pins=canonical_pins(pins)
    if type(timeout_seconds) not in (int,float) or not math.isfinite(timeout_seconds) or not 0<timeout_seconds<=60:
        raise ValueError('bounded_recovery_timeout_required')
    try:
        directory=ordinary(directory,pins=pins)
        with _lock(directory/'lease-owner.lock'):
            lease=_read(directory,pins)
            report=_cleanup(lease,time.monotonic()+timeout_seconds,pins)
            # Always attempt recovery. Ordinary cleanup cannot replace the original owner's seal.
            if expected_terminal_seal is not None and lease.get('terminal_seal')!=expected_terminal_seal:
                report.update(status='UNKNOWN',cleanup_complete=False)
                report['issues'].append('terminal_seal_mismatch')
            return report
    except BlockingIOError:return {'status':'OWNER_ACTIVE','cleanup_complete':False,'restart_permitted':False,'issues':['owner_active']}
    except Exception as error:return {'status':'UNKNOWN','cleanup_complete':False,'restart_permitted':False,'issues':[type(error).__name__]}
