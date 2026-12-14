"""Xarray-only material ownership DATA; ordinary volumes have no immutable CID."""
from copy import deepcopy
from datetime import datetime,timedelta
from pathlib import PurePosixPath, PureWindowsPath
import os
import re
from agent.evaluation.native_nontls_profile import XARRAY4493

OWNER='swe.xarray4493-material.owner'
TASK='swe.xarray4493-material.task'
COMMAND=['-I','-S','-B','-c','raise SystemExit(0)']


def _bind_source(actual,expected):
    if type(actual) is not str:
        return False
    if os.path.normcase(actual)==os.path.normcase(str(expected)):
        return True
    windows=PureWindowsPath(expected)
    return (windows.is_absolute() and re.fullmatch('[A-Za-z]:',windows.drive) is not None
            and actual=='/run/desktop/mnt/host/'+windows.drive[0].lower()+'/'+('/'.join(windows.parts[1:])))


def matches_reader_mounts(value,inputs,volume,owner):
    """Verify both actual Docker mounts and the original create declaration."""
    try:
        if assess_volume(volume,owner)!=volume or volume is None:
            return False
        actual=value['Mounts'];declared=value['HostConfig']['Mounts']
        if len(actual)!=2 or len(declared)!=2:
            return False
        bound={row['Destination']:row for row in actual}
        specs={row['Target']:row for row in declared}
        if set(bound)!=set(specs) or set(bound)!={'/trusted','/materials'}:
            return False
        trusted=bound['/trusted'];trusted_spec=specs['/trusted']
        mounted=bound['/materials'];volume_spec=specs['/materials']
        return (trusted['Type']=='bind' and trusted['RW'] is False and trusted['Propagation']=='rprivate'
                and _bind_source(trusted['Source'],inputs)
                and trusted_spec['Type']=='bind' and trusted_spec['ReadOnly'] is True
                and not trusted_spec.get('BindOptions') and _bind_source(trusted_spec['Source'],inputs)
                and mounted['Type']=='volume' and mounted['RW'] is False and mounted['Driver']=='local'
                and mounted['Name']==volume['Name'] and mounted['Source']==volume['Mountpoint']
                and mounted['Propagation']=='' and volume_spec['Type']=='volume'
                and volume_spec['ReadOnly'] is True and volume_spec['Source']==volume['Name']
                and volume_spec['VolumeOptions']=={'NoCopy':True})
    except (KeyError,TypeError,ValueError,AttributeError):
        return False


def assess_volume(value,owner,expected=None):
    keys=('Name','CreatedAt','Driver','Scope','Options','Mountpoint','Labels')
    if type(value) is not dict or any(k not in value for k in keys):return None
    result=deepcopy({k:value[k] for k in keys});name='swe-xarray4493-material-'+owner
    try:
        stamp=datetime.fromisoformat(result['CreatedAt'].replace('Z','+00:00'))
        mount=PurePosixPath(result['Mountpoint'])
        valid=(result['Name']==name and result['Driver']=='local' and result['Scope']=='local'
            and result['Options'] in (None,{}) and result['Labels']=={OWNER:owner,TASK:XARRAY4493.task_id}
            and stamp.utcoffset()==timedelta(0) and mount.is_absolute()
            and mount.as_posix()==result['Mountpoint'] and '..' not in mount.parts
            and mount.parts[-2:]==(name,'_data'))
    except (TypeError,ValueError,AttributeError):return None
    return result if valid and (expected is None or result==expected) else None


def assess_stager(value,owner,image_id,volume,expected=None):
    try:
        keys=('Id','Name','Created','Image','Config','HostConfig','Mounts')
        identity=deepcopy({k:value[k] for k in keys});config=value['Config'];host=value['HostConfig']
        labels={'org.opencontainers.image.version':'22.04',OWNER:owner,TASK:XARRAY4493.task_id}
        owned=(re.fullmatch('[a-f0-9]{64}',value['Id']) is not None
            and value['Name']=='/swe-xarray4493-stager-'+owner and value['Image']==image_id
            and config['Image']==XARRAY4493.image and config['Labels']==labels
            and datetime.fromisoformat(value['Created'].replace('Z','+00:00')).utcoffset()==timedelta(0))
        if expected is not None and identity!=expected:owned=False
        fields={'NetworkMode':'none','ReadonlyRootfs':True,'Privileged':False,'PidMode':'','IpcMode':'private',
            'PidsLimit':64,'Memory':1073741824,'MemorySwap':1073741824,'NanoCpus':1000000000,
            'Tmpfs':dict([XARRAY4493.tmpfs_spec.split(':',1)]),'CapDrop':['ALL'],
            'SecurityOpt':['no-new-privileges'],'LogConfig':{'Type':'none','Config':{}}}
        actual=value['Mounts'];declared=host['Mounts']
        mount=actual[0];spec=declared[0]
        ok=(owned and all(host.get(k)==v and type(host.get(k)) is type(v) for k,v in fields.items())
            and not any(host.get(k) for k in ('CapAdd','Devices','DeviceRequests','GroupAdd'))
            and config['User']=='65534:65534' and config['WorkingDir']=='/'
            and config['Entrypoint']==[XARRAY4493.python] and config['Cmd']==COMMAND
            and len(actual)==len(declared)==1 and mount['Type']=='volume'
            and mount['Name']==volume['Name'] and mount['Driver']=='local'
            and mount['Source']==volume['Mountpoint'] and mount['Destination']=='/materials'
            and mount['RW'] is True and spec['Type']=='volume' and spec['Source']==volume['Name']
            and spec['Target']=='/materials' and spec.get('ReadOnly',False) is False
            and spec.get('VolumeOptions')=={'NoCopy':True})
        state=value['State']
        never_started=(state.get('Running') is False and state.get('Status')=='created'
            and type(state.get('Pid')) is int and state['Pid']==0
            and state.get('StartedAt')=='0001-01-01T00:00:00Z')
        return {'owned':owned,'ok':ok and never_started,'identity':identity if owned else None}
    except (KeyError,TypeError,ValueError,AttributeError,IndexError):
        return {'owned':False,'ok':False,'identity':None}


def absent(kind,name,result):
    if (type(result.returncode) is not int or result.returncode==0 or result.error_code is not None
            or result.stdout not in (b'',b'[]',b'[]\n',b'[]\r\n')):return False
    if kind=='volume':messages=('Error response from daemon: get '+name+': no such volume',
        'Error response from daemon: volume '+name+' not found','Error: No such volume: '+name)
    else:messages=('Error response from daemon: No such container: '+name,'Error: No such object: '+name)
    return result.stderr in {v.encode()+end for v in messages for end in (b'',b'\n',b'\r\n')}
