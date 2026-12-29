"""Closed NoTLS container lifecycle under a caller-owned durable lease."""
import importlib
import json
import math
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import threading
import time
import uuid

from agent.evaluation.native_result import NativeCaseRejection
from agent.evaluation.repository_observer import tree_fingerprint
from agent.evaluation import native_xarray4094 as pandas144
from agent.evaluation.native_nontls_profile import FLASK4045, XARRAY4493, canonical_pins

LIMIT=12*1024*1024


def expected_container(value,inputs,owner,local_id,*,pins,materials_root=None,material_volume=None,pandas_root=None):
    """Exact fixed profile, including the profile-specific read-only mounts."""
    canonical_pins(pins)
    IMAGE,LABEL,PYTHON=pins.image,pins.label,pins.python
    try:
        h,c,m=value['HostConfig'],value['Config'],value['Mounts']
        fields={'NetworkMode':'none','ReadonlyRootfs':True,'Privileged':False,'PidMode':'',
            'IpcMode':'private','PidsLimit':pins.pids_limit,'Memory':pins.memory_bytes,'MemorySwap':pins.memory_bytes,
            'NanoCpus':1000000000,'Tmpfs':dict([pins.tmpfs_spec.split(':',1)])}
        mounts={'/trusted':inputs.resolve()}
        if material_volume is not None:
            if pins is not XARRAY4493 or materials_root is not None:return False
        elif pins is XARRAY4493:
            if (not isinstance(materials_root,Path) or not materials_root.is_absolute()
                    or any(p.is_symlink() or p.is_junction() for p in (materials_root,*materials_root.parents))
                    or not materials_root.is_dir() or materials_root.resolve()!=materials_root):return False
            mounts['/materials']=materials_root
        elif materials_root is not None:return False
        if pandas_root is not None:
            pandas144.pandas_bind(pins, pandas_root)
            if inputs.resolve().is_relative_to(pandas_root) or pandas_root.is_relative_to(inputs.resolve()):
                return False
            mounts[pandas144.TARGET]=pandas_root
        actual={row['Destination']:row for row in m}
        if pandas_root is not None and 'noexec' in actual[pandas144.TARGET].get('Mode','').split(','):
            return False
        if material_volume is not None:
            from .native_xarray4493.material_volume_contract import matches_reader_mounts
            mounts_ok=matches_reader_mounts(value,inputs.resolve(),material_volume,owner)
        else:
            mounts_ok=(len(m)==len(mounts) and set(actual)==set(mounts)
                and all(actual[target]['Type']=='bind' and actual[target]['RW'] is False
                    and actual[target]['Source']==str(source) and actual[target]['Propagation']=='rprivate'
                    for target,source in mounts.items()))
        return (value['Image']==local_id and all(h.get(k)==v for k,v in fields.items())
            and not h.get('CapAdd') and not h.get('GroupAdd') and not h.get('Devices')
            and not h.get('DeviceRequests') and h['LogConfig']['Type']=='none'
            and h['SecurityOpt']==['no-new-privileges']
            and {v.removeprefix('CAP_') for v in h['CapDrop']}=={'ALL'}
            and c['Image']==IMAGE and c['User']=='65534:65534' and c['WorkingDir']=='/'
            and c['Entrypoint']==[PYTHON] and c['Cmd']==['-I','-S','-B','/trusted/shim.py']
            and c['Labels']=={'org.opencontainers.image.version':'22.04',LABEL:owner}
            and mounts_ok)
    except (KeyError,TypeError,AttributeError,OSError,ValueError):return False


def observe(prepared,lease,*,pins,timeout_seconds=150,execution_deadline=None,pandas_root=None):
    """No replay: a durable intent precedes create; GO never renews the deadline."""
    canonical_pins(pins)
    if pandas_root is not None:
        pandas144.pandas_bind(pins, pandas_root)
    if pins is not FLASK4045 and execution_deadline is None:
        raise ValueError(f'{pins.key}_execution_deadline_required')
    ownership=importlib.import_module('agent.evaluation.native_flask.ownership' if pins is FLASK4045
        else 'agent.evaluation.native_nontls_lease')
    owner_kwargs={} if pins is FLASK4045 else {'pins':pins}
    package='agent.evaluation.native_'+pins.key
    IMAGE,LABEL,PYTHON=pins.image,pins.label,pins.python
    entered=time.monotonic()
    if (type(timeout_seconds) not in (int,float) or not math.isfinite(timeout_seconds)
            or not 0<timeout_seconds<=pins.case_limit_seconds):raise ValueError(f'bounded_{pins.key}_case_timeout_required')
    if (lease.get('_pins') is not pins or not lease.get('_active') or lease.get('closed') or lease.get('creation_unknown')
            or lease.get('creation_in_flight')
            or lease.get('_deadlines')!=(lease.get('deadline'),lease.get('cleanup_deadline'))):
        raise ValueError(f'live_unspent_{pins.key}_owner_required')
    if execution_deadline is not None and (type(execution_deadline) not in (int,float)
            or not math.isfinite(execution_deadline)):
        raise ValueError('finite_execution_deadline_required')
    deadline=min(lease['deadline'],entered+timeout_seconds)
    cleanup_end=min(lease['cleanup_deadline'],entered+timeout_seconds+15)
    if execution_deadline is not None:
        deadline=min(deadline,execution_deadline)
        cleanup_end=min(cleanup_end,execution_deadline+15)
    result={'status':'REJECTED','execution_admitted':False,'execution_started':False,'gate_released':False,
        'parent_gate_passed':False,'candidate_import_verified':False,'cleanup_complete':False,'creation_unknown':False}
    process=None;readers=[];output=[bytearray(),bytearray()];failed=threading.Event();directory=None;owns_case=False
    volume=None
    def remaining(limit):
        left=deadline-time.monotonic()
        if left<=0:raise ValueError(f'{pins.key}_case_deadline')
        return min(left,limit)
    def docker(*args,limit=10):
        value=ownership.command(*args,timeout=remaining(limit))
        if value.returncode or len(value.stdout)>262144 or len(value.stderr)>65536:
            raise ValueError(f'{pins.key}_docker_rpc_failed')
        remaining(10)
        return value.stdout
    try:
        remaining(10)
        material=importlib.import_module(pins.material_module or (package+'.candidate'))
        prepared_type = getattr(material, pins.prepared_type_name)
        def validate_candidate_inputs(value):
            if pins is FLASK4045:material.validate_candidate_inputs(value)
            else:material.validate_candidate_inputs(value,execution_deadline=deadline)
        if type(prepared) is not prepared_type:raise ValueError(f'public_prepared_{pins.key}_candidate_required')
        if pins is XARRAY4493 and (execution_deadline!=prepared.execution_deadline or lease['deadline']!=prepared.execution_deadline):
            raise ValueError('original_xarray4493_deadline_not_extensible')
        pandas_mount=None
        if pandas_root is not None:
            if prepared.profile_key != pins.key:
                raise ValueError('pandas_profile_mismatch')
            pandas_mount=pandas144.verify_projection(pins,pandas_root)
            result['pandas144_tree_sha256']=pandas144.TREE_SHA256
        validate_candidate_inputs(prepared);remaining(10)
        materials_root=ownership.ordinary(prepared.materials,**owner_kwargs) if pins is XARRAY4493 else None
        directory=ownership.ordinary(prepared.directory,**owner_kwargs)
        if (directory/'consume.started').exists() or (directory/'observation.json').exists():
            # Its original lease, not this new caller, owns any prior RPC outcome.
            lease.update(creation_unknown=True,closed=True,cleanup_complete=False)
            ownership.save_lease(lease,**owner_kwargs)
            raise ValueError(f'{pins.key}_case_already_started_unknown_no_replay')
        # The exclusive marker is never removed, even if no create response arrives.
        with (directory/'consume.started').open('x',encoding='utf-8') as marker:
            json.dump({'owner':lease['owner'],'lease_directory':lease['directory']},marker)
            marker.flush();os.fsync(marker.fileno())
        owns_case=True
        case=ownership.ordinary(lease['directory'],**owner_kwargs)/('case-'+uuid.uuid4().hex[:12]);case.mkdir()
        inputs=case/'inputs';shutil.copytree(prepared.inputs,inputs,symlinks=False)
        if tree_fingerprint(inputs)!=tree_fingerprint(prepared.inputs):raise ValueError('copied_materials_changed')
        validate_candidate_inputs(prepared);remaining(10)
        if pins is XARRAY4493 and lease.get('_material_archive') is not None:
            from .native_xarray4493.material_volume import ready_material_volume,stage_material_archive
            if 'material_transport' not in lease:
                manifest=(materials_root/'manifest.json').read_bytes()
                stage_material_archive(lease['_material_archive'],manifest,lease,execution_deadline=deadline)
            volume=ready_material_volume(lease,execution_deadline=deadline)
            result['material_volume']=volume
        elif 'material_transport' in lease:
            raise ValueError('material_volume_requires_trusted_lease_opt_in')
        local=json.loads(docker('image','inspect',IMAGE))[0]
        if (IMAGE not in local['RepoDigests'] or local['Os']!='linux' or local['Architecture']!='amd64'
                or not re.fullmatch('sha256:[a-f0-9]{64}',local['Id'])):raise ValueError('fixed_image_identity')
        token=uuid.uuid4().hex;name=pins.name_prefix+uuid.uuid4().hex
        gate_wait=pins.gate_wait_seconds
        shim=("import os,select,sys\nprint('READY:"+token+"',flush=True)\n"
            f"if not select.select([sys.stdin],[],[],{gate_wait})[0]:raise RuntimeError('gate timeout')\n"
            "if sys.stdin.readline()!='GO:"+token+"\\n':raise RuntimeError('gate denied')\n"
            "os.execve("+repr(PYTHON)+","+repr([PYTHON,*pins.guest_argv])+","
            "{'PATH':'/usr/bin:/bin','HOME':'/tmp','PYTHONDONTWRITEBYTECODE':'1'})\n")
        (inputs/'shim.py').write_text(shim,encoding='utf-8',newline='\n')
        frozen=tree_fingerprint(inputs)
        result.update(inputs_sha256=frozen,candidate_sha256=prepared.candidate_sha256,
            environment_sha256=prepared.environment_sha256)
        remaining(10);ownership.begin_container(lease,name,inputs,local['Id'],**owner_kwargs)
        extra_mount=[]
        if volume is not None:
            extra_mount=['--mount',f"type=volume,source={volume['Name']},target=/materials,readonly,volume-nocopy"]
        elif pins is XARRAY4493:
            extra_mount=['--mount',f'type=bind,source={materials_root},target=/materials,readonly']
        elif pandas_mount is not None:
            extra_mount=['--mount',pandas_mount]
        memory=pins.memory_flag
        response=docker('create','--interactive','--pull','never','--name',name,'--label',LABEL+'='+lease['owner'],
            '--network','none','--read-only','--user','65534:65534','--cap-drop','ALL',
            '--security-opt','no-new-privileges','--pids-limit',str(pins.pids_limit),'--memory',memory,
            '--memory-swap',memory,'--cpus','1','--log-driver','none','--workdir','/',
            '--tmpfs',pins.tmpfs_spec,'--mount',
            f'type=bind,source={inputs},target=/trusted,readonly',*extra_mount,
            '--entrypoint',PYTHON,IMAGE,'-I','-S','-B','/trusted/shim.py').strip()
        if not re.fullmatch(b'[a-f0-9]{64}',response):raise ValueError(f'{pins.key}_creation_identity_unknown')
        cid=response.decode();inspected=docker('inspect',cid);value=json.loads(inspected)[0]
        if value.get('Id')!=cid:raise ValueError(f'{pins.key}_creation_identity_unknown')
        ownership.confirm_container(lease,name,value,**owner_kwargs)
        (directory/'inspection.json').write_bytes(inspected)
        if not expected_container(value,inputs,lease['owner'],local['Id'],pins=pins,
                materials_root=materials_root if volume is None else None,
                **({'pandas_root':pandas_root} if pandas_root is not None else {}),
                **({'material_volume':volume} if volume is not None else {})):
            raise ValueError('parent_isolation_changed')
        remaining(10)
        process=subprocess.Popen(['docker','start','--attach','--interactive',cid],stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,stderr=subprocess.PIPE,shell=False)
        result['execution_started']=True;ready=queue.Queue()
        def drain(stream,sink,notify):
            first=True
            try:
                while chunk:=stream.readline(65536):
                    if len(sink)+len(chunk)>LIMIT:failed.set();break
                    sink.extend(chunk)
                    if notify and first:ready.put(chunk);first=False
            except OSError:failed.set()
            finally:stream.close()
        for index,stream in enumerate((process.stdout,process.stderr)):
            thread=threading.Thread(target=drain,args=(stream,output[index],index==0),daemon=True)
            thread.start();readers.append(thread)
        if ready.get(timeout=remaining(12))!=('READY:'+token+'\n').encode():raise ValueError('wrong_parent_ready')
        validate_status=importlib.import_module(pins.runtime_module or (package+'.runtime')).validate_status
        facts={}
        for key,path in (('status','/proc/1/status'),('cmdline','/proc/1/cmdline')):
            data=docker('exec',cid,'/bin/cat',path,limit=4)
            if len(data)>8192:raise ValueError('parent_status_read_failed')
            facts[key]=data.decode()
        if pandas_root is not None:
            pandas144.verify_mountinfo(docker('exec',cid,'/bin/cat','/proc/1/mountinfo',limit=4))
            facts['pandas144_mount_verified']=True
        (directory/'parent-facts.json').write_text(json.dumps(facts),encoding='utf-8')
        validate_candidate_inputs(prepared)
        if (not validate_status(facts['status']) or facts['cmdline'].split('\0')!=[PYTHON,'-I','-S','-B','/trusted/shim.py','']
                or failed.is_set() or tree_fingerprint(inputs)!=frozen):raise ValueError('parent_gate_denied')
        if pins is XARRAY4493:
            importlib.import_module(package+'.materials').validate_materials(materials_root,execution_deadline=deadline,strict_layout=True)
            if volume is not None and ready_material_volume(lease,execution_deadline=deadline)!=volume:
                raise ValueError('material_volume_changed_before_go')
        if pandas_root is not None:
            pandas144.verify_projection(pins,pandas_root)
        remaining(10);result['parent_gate_passed']=True
        process.stdin.write(('GO:'+token+'\n').encode());process.stdin.flush();process.stdin.close()
        result['gate_released']=True
        while process.poll() is None and not failed.is_set():remaining(10);time.sleep(min(.05,remaining(.05)))
        for thread in readers:thread.join(timeout=remaining(2))
        if failed.is_set() or any(t.is_alive() for t in readers) or process.returncode:raise ValueError('consumer_process_failed')
        guest=json.loads(bytes(output[0]).split(b'\n',1)[1])
        (directory/'guest-result.json').write_text(json.dumps(guest),encoding='utf-8')
        status = 'OBSERVED'
        if pins is not FLASK4045:
            try:
                importlib.import_module(pins.result_module or (package+'.result')).validate_guest(
                    prepared, guest, execution_deadline=deadline)
            except NativeCaseRejection:
                # Still require the full lifecycle, identity and cleanup checks below.
                status = 'CASE_REJECTED'
        if (guest.get('phase')!='completed' or guest.get('candidate_import_verified') is not True
                or guest.get('cleanup_children') is not True or guest.get('source_unchanged') is not True
                or guest.get('candidate_sha256')!=prepared.candidate_sha256
                or guest.get('environment_sha256')!=prepared.environment_sha256
                or type(guest.get('exit_code')) is not int):raise ValueError('guest_execution_incomplete')
        if tree_fingerprint(inputs)!=frozen:raise ValueError('inputs_changed_after_gate')
        if pins is XARRAY4493:
            importlib.import_module(package+'.materials').validate_materials(materials_root,execution_deadline=deadline,strict_layout=True)
            if volume is not None and ready_material_volume(lease,execution_deadline=deadline)!=volume:
                raise ValueError('material_volume_changed_after_guest')
        if pandas_root is not None:
            pandas144.verify_projection(pins,pandas_root)
        remaining(10)
        result.update(status=status,candidate_import_verified=True,phase=guest['phase'],tests_exit_code=guest['exit_code'])
    except Exception as error:
        result.update(status='ERROR' if result['execution_started'] or lease['creation_in_flight'] else 'REJECTED',
            error_type=type(error).__name__,error_message=str(error)[:200])
    finally:
        if process is not None and process.poll() is None:
            try:
                if not process.stdin.closed:process.stdin.close()
                process.kill();process.wait(timeout=max(.001,min(3,cleanup_end-time.monotonic())))
            except (OSError,subprocess.SubprocessError):result['attach_cleanup_error']=True
        try:
            cleanup_fn=ownership.cleanup_flask if pins is FLASK4045 else ownership.cleanup
            cleanup=cleanup_fn(lease,deadline=cleanup_end,**owner_kwargs)
            case_clean=cleanup['cleanup_complete']
            if volume is not None and cleanup['status']=='RETAINED':
                case_clean=cleanup.get('case_cleanup_complete') is True and not cleanup['issues']
                result.update(material_volume_retained=True,owner_cleanup_complete=False)
            result.update(cleanup_complete=case_clean,cleanup_issues=cleanup['issues'],
                creation_unknown=lease['creation_unknown'])
        except Exception as error:result.update(cleanup_complete=False,cleanup_error=type(error).__name__)
        result['creation_unknown']=bool(lease['creation_unknown'] or lease['creation_in_flight'])
        for thread in readers:thread.join(timeout=max(0,min(2,cleanup_end-time.monotonic())))
        if any(t.is_alive() for t in readers):result['cleanup_complete']=False
        if not result['cleanup_complete']:
            result['status']='ERROR';lease.update(closed=True,cleanup_complete=False)
            try:ownership.save_lease(lease,**owner_kwargs)
            except Exception as error:result['journal_error']=type(error).__name__
        if directory is not None and owns_case:
            try:
                (directory/'stdout.log').write_bytes(output[0]);(directory/'stderr.log').write_bytes(output[1])
                (directory/'observation.json').write_text(json.dumps(result),encoding='utf-8')
            except OSError as error:result.update(status='ERROR',output_error=type(error).__name__)
    return result
