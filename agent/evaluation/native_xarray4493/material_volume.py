"""One fixed material transport per active Xarray lease; no guest execution."""
from copy import deepcopy
import json
import math
from pathlib import Path
import re
import time
import uuid
from agent.evaluation.native_nontls_profile import XARRAY4493
from .material_volume_contract import assess_volume,assess_stager,absent,OWNER,TASK,COMMAND


def validate_transport(lease):
    """Strict v2 extension; legacy records must not invent transport resources."""
    if lease.get('schema_version')!=2 or type(lease.get('schema_version')) is not int:return False
    record=lease.get('material_transport');owner=lease.get('owner')
    keys={'owner','phase','archive','volume_attempted','volume_identity','volume_absent','stager'}
    if (type(record) is not dict or set(record)!=keys or record['owner']!=owner
            or type(owner) is not str or re.fullmatch('[a-f0-9]{32}',owner) is None
            or record['phase'] not in ('INTENT','VOLUME_INTENT','VOLUME_READY','STAGER_INTENT',
                'UPLOAD_INTENT','UPLOADED','READY','UNKNOWN','CLEANED')
            or any(type(record[k]) is not bool for k in ('volume_attempted','volume_absent'))):return False
    archive=record['archive']
    if archive is not None and (type(archive) is not dict or set(archive)!={'sha256','size_bytes','manifest_sha256'}
            or type(archive['size_bytes']) is not int or archive['size_bytes']!=136232960
            or archive['sha256']!='d8ac7d28698ca5c549ed4eb19490453dd8d614945b963e73d630a028db308406'
            or archive['manifest_sha256']!='f6dc09cd0a583a0c4f700a0e2cb6d2f95f09222a34ae918b45da15610780cfda'):return False
    volume=record['volume_identity'];row=record['stager']
    if volume is not None and assess_volume(volume,owner)!=volume:return False
    if ((volume is not None or not record['volume_absent']) and not record['volume_attempted']
            or row is not None and (volume is None or archive is None)):
        return False
    if record['phase']=='INTENT' and (record['volume_attempted'] or volume is not None or row is not None):return False
    if record['phase'] in ('VOLUME_READY','STAGER_INTENT','UPLOAD_INTENT','UPLOADED','READY'):
        if volume is None or archive is None or not record['volume_attempted']:return False
    if row is not None:
        if (type(row) is not dict or set(row)!={'id','image_id','identity','removed'}
                or type(row['removed']) is not bool or type(row['image_id']) is not str
                or re.fullmatch('sha256:[a-f0-9]{64}',row['image_id']) is None
                or row['id'] is not None and (type(row['id']) is not str or re.fullmatch('[a-f0-9]{64}',row['id']) is None)):
            return False
        if row['identity'] is not None:
            identity=row['identity']
            if (type(identity) is not dict or volume is None or identity.get('Id')!=row['id']
                    or not assess_stager({**identity,'State':{}},owner,row['image_id'],volume)['owned']):return False
    if record['phase']=='READY' and (archive is None or volume is None or row is None or not row['removed']
            or row['id'] is None or row['identity'] is None or record['volume_absent']):return False
    if record['phase']=='CLEANED' and (not record['volume_absent'] or row is not None and not row['removed']):return False
    return True


def new_transport(lease):
    from agent.evaluation import native_nontls_lease as owner
    if 'material_transport' in lease:raise ValueError('singleton_material_transport')
    if (lease.get('_pins') is not XARRAY4493 or lease.get('_active') is not True or lease.get('closed')
            or lease.get('creation_unknown') or lease.get('creation_in_flight') or lease.get('containers')
            or lease.get('_deadlines')!=(lease.get('deadline'),lease.get('cleanup_deadline'))
            or time.monotonic()>=lease['deadline']):raise ValueError('fresh_active_xarray_owner_required')
    lease.update(schema_version=2,material_transport={'owner':lease['owner'],'phase':'INTENT','archive':None,
        'volume_attempted':False,'volume_identity':None,'volume_absent':True,'stager':None})
    owner.save_lease(lease,pins=XARRAY4493)
    return deepcopy(lease['material_transport'])


def _save(lease):
    from agent.evaluation.native_nontls_lease import save_lease
    save_lease(lease,pins=XARRAY4493)


def _call(lease,argv,end,call,stdin_path=None,timeout=10):
    from .material_volume_command import docker_call
    if call is not None:return call(argv,deadline=end,stdin_path=stdin_path,timeout=timeout)
    from agent.evaluation.native_nontls_lease import ordinary
    directory=ordinary(lease['directory'],pins=XARRAY4493)/'material-rpc'
    directory.mkdir(exist_ok=True)
    return docker_call(argv,directory=directory,label='01-'+uuid.uuid4().hex,
        deadline=end,stdin_path=stdin_path,timeout=timeout)


def _checked(result):
    if result.error_code is not None or type(result.returncode) is not int or result.returncode!=0:
        raise ValueError('material_volume_rpc_unknown')
    return result


def _inspect(lease,kind,name,end,call):
    result=_call(lease,[kind,'inspect',name],end,call)
    if absent(kind,name,result):return None
    values=json.loads(_checked(result).stdout)
    if type(values) is not list or len(values)!=1:raise ValueError('single_material_resource_required')
    return values[0]


def ready_material_volume(lease,*,execution_deadline):
    """Recheck the exact single RO volume identity for this active owner."""
    if (not validate_transport(lease) or lease.get('_pins') is not XARRAY4493
            or lease.get('_active') is not True or lease.get('closed')
            or lease.get('creation_in_flight') or lease.get('creation_unknown')
            or not time.monotonic()<execution_deadline<=lease['deadline']):
        raise ValueError('live_ready_material_owner_required')
    record=lease['material_transport']
    if record['phase']!='READY':
        raise ValueError('material_volume_not_ready')
    fixed=record['volume_identity']
    actual=_inspect(lease,'volume',fixed['Name'],execution_deadline,None)
    if assess_volume(actual,lease['owner'],fixed) is None:
        raise ValueError('material_volume_identity_changed')
    if _inspect(lease,'container',record['stager']['id'],execution_deadline,None) is not None:
        raise ValueError('stager_removal_unconfirmed')
    return deepcopy(fixed)


def cleanup_material_volume(lease,*,deadline,call=None):
    """Remove only this singleton's owned stager, then its exact volume; never replay."""
    if not validate_transport(lease):raise ValueError('invalid_material_transport')
    record=lease['material_transport'];owner=lease['owner'];volume_name='swe-xarray4493-material-'+owner
    row=record['stager']
    if row is not None:
        lookup=row['id'] or 'swe-xarray4493-stager-'+owner
        value=_inspect(lease,'container',lookup,deadline,call)
        if value is not None:
            checked=assess_stager(value,owner,row['image_id'],record['volume_identity'],row['identity'])
            if not checked['owned']:raise ValueError('stager_cleanup_identity_unknown')
            row.update(id=value['Id'],identity=checked['identity']);_save(lease)
            _checked(_call(lease,['container','rm','--force',row['id']],deadline,call))
            if _inspect(lease,'container',row['id'],deadline,call) is not None:raise ValueError('stager_absence_unknown')
        row['removed']=True;_save(lease)
    if record['volume_attempted']:
        value=_inspect(lease,'volume',volume_name,deadline,call)
        if value is not None:
            identity=assess_volume(value,owner,record['volume_identity'])
            if identity is None:raise ValueError('material_volume_cleanup_identity_unknown')
            record['volume_identity']=identity;_save(lease)
            _checked(_call(lease,['volume','rm',volume_name],deadline,call))
            if _inspect(lease,'volume',volume_name,deadline,call) is not None:raise ValueError('volume_absence_unknown')
        record['volume_absent']=True
    record['phase']='CLEANED';_save(lease)
    return True


def stage_material_archive(packet,manifest_bytes,lease,*,execution_deadline,call=None):
    """Validate fixed archive, upload once through a never-started stager, seal RO readiness.

    This public transport seam does not mount or execute a candidate. Caller owns
    the lease lock and excludes concurrent writers and untrusted daemon access.
    """
    from .archive import MaterialArchive,validate_material_archive
    from .profile import MATERIAL_MANIFEST,sha
    if (type(packet) is not MaterialArchive or type(manifest_bytes) is not bytes
            or sha(manifest_bytes)!=MATERIAL_MANIFEST or lease.get('_pins') is not XARRAY4493
            or lease.get('_active') is not True or lease.get('closed') or lease.get('containers')
            or lease.get('creation_unknown') or lease.get('creation_in_flight')
            or lease.get('_deadlines')!=(lease.get('deadline'),lease.get('cleanup_deadline'))
            or type(execution_deadline) not in (int,float) or not math.isfinite(execution_deadline)
            or not time.monotonic()<execution_deadline<=lease['deadline']):raise ValueError('original_material_transport_authority')
    if validate_material_archive(packet.path,manifest_bytes,execution_deadline=execution_deadline)!=packet:
        raise ValueError('material_archive_changed')
    new_transport(lease);record=lease['material_transport'];owner=lease['owner']
    pending=deepcopy(record)
    pending['archive']={k:getattr(packet,k) for k in ('sha256','size_bytes','manifest_sha256')}
    if not validate_transport({**lease,'material_transport':pending}):raise ValueError('fixed_canonical_material_archive_required')
    record.update(pending);_save(lease)
    end=execution_deadline;volume_name='swe-xarray4493-material-'+owner;stager_name='swe-xarray4493-stager-'+owner
    try:
        if _inspect(lease,'volume',volume_name,end,call) is not None:raise ValueError('material_volume_collision')
        image=_inspect(lease,'image',XARRAY4493.image,end,call)
        if (image is None or image.get('Os')!='linux' or image.get('Architecture')!='amd64'
                or XARRAY4493.image not in image.get('RepoDigests',[])
                or image.get('Id')!='sha256:91dbe578c878ea0e7ca979bcbefd7729c048d50e69965a5e6bb442450f1db3de'
                or image['Config'].get('Labels')!={'org.opencontainers.image.version':'22.04'}):
            raise ValueError('fixed_material_image_required')
        record.update(volume_attempted=True,volume_absent=False,phase='VOLUME_INTENT');_save(lease)
        lease['creation_in_flight']=True;_save(lease)
        created=_checked(_call(lease,['volume','create','--driver','local','--label',OWNER+'='+owner,
            '--label',TASK+'='+XARRAY4493.task_id,volume_name],end,call))
        if created.stdout.strip()!=volume_name.encode():raise ValueError('material_volume_create_receipt')
        volume=assess_volume(_inspect(lease,'volume',volume_name,end,call),owner)
        if volume is None:raise ValueError('created_material_volume_identity_unknown')
        record.update(volume_identity=volume,phase='VOLUME_READY');lease['creation_in_flight']=False;_save(lease)
        if _inspect(lease,'container',stager_name,end,call) is not None:raise ValueError('material_stager_collision')
        row={'id':None,'image_id':image['Id'],'identity':None,'removed':False}
        record.update(stager=row,phase='STAGER_INTENT');lease['creation_in_flight']=True;_save(lease)
        args=['create','--pull','never','--name',stager_name,'--label',OWNER+'='+owner,
            '--label',TASK+'='+XARRAY4493.task_id,'--network','none','--read-only','--user','65534:65534',
            '--cap-drop','ALL','--security-opt','no-new-privileges','--pids-limit','64','--memory','1g',
            '--memory-swap','1g','--cpus','1','--log-driver','none','--workdir','/','--ipc','private',
            '--tmpfs',XARRAY4493.tmpfs_spec,'--mount','type=volume,source='+volume_name+',target=/materials,volume-nocopy',
            '--entrypoint',XARRAY4493.python,XARRAY4493.image,*COMMAND]
        cid=_checked(_call(lease,args,end,call)).stdout.strip().decode('ascii')
        if re.fullmatch('[a-f0-9]{64}',cid) is None:raise ValueError('material_stager_cid_unknown')
        row['id']=cid;_save(lease)
        value=_inspect(lease,'container',cid,end,call)
        observed=assess_stager(value,owner,image['Id'],volume)
        if not observed['owned']:raise ValueError('material_stager_identity_unknown')
        row['identity']=observed['identity'];lease['creation_in_flight']=False;_save(lease)
        if not observed['ok']:raise ValueError('never_started_material_stager_required')
        record['phase']='UPLOAD_INTENT';_save(lease)
        _checked(_call(lease,['cp','-a','-',cid+':/materials'],end,call,stdin_path=packet.path,timeout=90))
        if validate_material_archive(packet.path,manifest_bytes,execution_deadline=end)!=packet:raise ValueError('uploaded_archive_changed')
        value=_inspect(lease,'container',cid,end,call)
        if not assess_stager(value,owner,image['Id'],volume,row['identity'])['ok']:raise ValueError('stager_changed_after_upload')
        if assess_volume(_inspect(lease,'volume',volume_name,end,call),owner,volume) is None:raise ValueError('volume_changed_after_upload')
        record['phase']='UPLOADED';_save(lease)
        _checked(_call(lease,['container','rm','--force',cid],end,call))
        if _inspect(lease,'container',cid,end,call) is not None:raise ValueError('stager_removal_unconfirmed')
        row['removed']=True;record['phase']='READY';_save(lease)
        return deepcopy(record)
    except BaseException:
        record['phase']='UNKNOWN';lease.update(creation_unknown=True,closed=True);_save(lease)
        raise
