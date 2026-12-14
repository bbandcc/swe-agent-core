"""Transport state DATA with fake CLI/archive validator, never real material admission."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from agent.evaluation import native_nontls_lease as owner
from agent.evaluation.native_nontls_profile import XARRAY4493
from agent.evaluation.native_xarray4493.archive import MaterialArchive
from agent.evaluation.native_xarray4493.material_volume import stage_material_archive,cleanup_material_volume
from agent.evaluation.native_xarray4493.material_volume_command import CommandResult
from agent.evaluation.native_xarray4493.material_volume_contract import OWNER,TASK,COMMAND


class FakeCli:
    def __init__(self):self.volume=None;self.stager=None;self.uploads=0;self.unknown=False;self.foreign=False;self.remove_fails=False
    def __call__(self,args,**kwargs):
        if args[:2]==['image','inspect']:
            return self.ok([{'Id':XARRAY4493.image.split('@')[1],'Os':'linux','Architecture':'amd64',
                'RepoDigests':[XARRAY4493.image],'Config':{'Labels':{'org.opencontainers.image.version':'22.04'}}}])
        if args[1:2]==['inspect']:
            value=self.volume if args[0]=='volume' else self.stager
            if value is not None:return self.ok([value])
            text=('Error response from daemon: get '+args[2]+': no such volume' if args[0]=='volume'
                else 'Error response from daemon: No such container: '+args[2])
            return CommandResult(1,b'[]\n',text.encode()+b'\n',None)
        if args[:2]==['volume','create']:
            name=args[-1];who=name.rsplit('-',1)[1]
            self.volume={'Name':name,'CreatedAt':'2026-12-12T00:00:00Z','Driver':'local','Scope':'local','Options':None,
                'Mountpoint':'/var/lib/docker/volumes/'+name+'/_data','Labels':{OWNER:who,TASK:XARRAY4493.task_id}}
            return CommandResult(0,name.encode()+b'\n',b'',None)
        if args[0]=='create':
            name=args[args.index('--name')+1];who=name.rsplit('-',1)[1];vol=self.volume
            self.stager={'Id':'a'*64,'Name':'/'+name,'Created':'2026-12-12T00:00:01Z','Image':XARRAY4493.image.split('@')[1],
                'Config':{'Image':XARRAY4493.image,'Labels':{'org.opencontainers.image.version':'22.04',OWNER:who,TASK:XARRAY4493.task_id},
                    'User':'65534:65534','WorkingDir':'/','Entrypoint':[XARRAY4493.python],'Cmd':COMMAND},
                'HostConfig':{'NetworkMode':'none','ReadonlyRootfs':True,'Privileged':False,'PidMode':'','IpcMode':'private',
                    'PidsLimit':64,'Memory':1073741824,'MemorySwap':1073741824,'NanoCpus':1000000000,
                    'Tmpfs':dict([XARRAY4493.tmpfs_spec.split(':',1)]),'CapDrop':['ALL'],
                    'SecurityOpt':['no-new-privileges'],'LogConfig':{'Type':'none','Config':{}},
                    'Mounts':[{'Type':'volume','Source':vol['Name'],'Target':'/materials','VolumeOptions':{'NoCopy':True}}]},
                'Mounts':[{'Type':'volume','Name':vol['Name'],'Driver':'local','Source':vol['Mountpoint'],'Destination':'/materials','RW':True}],
                'State':{'Status':'created','Running':False,'Pid':0,'StartedAt':'0001-01-01T00:00:00Z'}}
            if self.foreign:self.stager['Config']['Labels'][OWNER]='f'*32
            if self.unknown:return CommandResult(None,b'',b'','COMMAND_TimeoutError')
            return CommandResult(0,b'a'*64+b'\n',b'',None)
        if args[0]=='cp':self.uploads+=1;return CommandResult(0,b'',b'',None)
        if args[:2]==['container','rm']:self.stager=None;return CommandResult(0,b'a'*64+b'\n',b'',None)
        if args[:2]==['volume','rm']:
            if self.remove_fails:return CommandResult(1,b'',b'in use',None)
            self.volume=None;return CommandResult(0,b'',b'',None)
        raise AssertionError(args)
    def ok(self,value):return CommandResult(0,json.dumps(value).encode(),b'',None)


class VolumeLifecycleTests(unittest.TestCase):
    def exercise(self,action):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);packet=MaterialArchive(root/'test-data.tar',
                'd8ac7d28698ca5c549ed4eb19490453dd8d614945b963e73d630a028db308406',136232960,
                'f6dc09cd0a583a0c4f700a0e2cb6d2f95f09222a34ae918b45da15610780cfda')
            end=time.monotonic()+120;fake=FakeCli()
            with patch('agent.evaluation.native_xarray4493.archive.validate_material_archive',return_value=packet),\
                    patch('agent.evaluation.native_xarray4493.profile.MATERIAL_MANIFEST',hashlib.sha256(b'{}').hexdigest()),\
                    patch('agent.evaluation.native_xarray4493.material_volume_command.docker_call',side_effect=fake):
                with owner.lease_owner(root/'owner',pins=XARRAY4493,execution_deadline=end) as lease:
                    action(lease,packet,end,fake)
            return fake

    def test_upload_once_stager_absent_shared_volume_retained_then_terminal_sealed(self):
        def action(lease,packet,end,fake):
            record=stage_material_archive(packet,b'{}',lease,execution_deadline=end)
            self.assertEqual(record['phase'],'READY');self.assertIsNone(fake.stager);self.assertEqual(fake.uploads,1)
            case=owner.cleanup(lease,pins=XARRAY4493)
            self.assertTrue(case['case_cleanup_complete']);self.assertFalse(case['cleanup_complete'])
            self.assertFalse(lease['cleanup_complete']);self.assertFalse(lease['closed']);self.assertIsNotNone(fake.volume)
            with self.assertRaisesRegex(ValueError,'singleton'):stage_material_archive(packet,b'{}',lease,execution_deadline=end)
            result=owner.seal_xarray4493(lease)
            self.assertTrue(result['cleanup_complete']);self.assertIsNone(fake.volume)
            self.assertEqual(lease['terminal_seal']['version'],2)
            self.assertTrue(owner.xarray4493_owner_is_sealed(lease))
            lease['material_transport']['archive']['sha256']='0'*64
            self.assertFalse(owner.xarray4493_owner_is_sealed(lease))
            lease['material_transport']['archive']['sha256']=packet.sha256
        self.exercise(action)

    def test_unknown_create_is_never_replayed_and_owned_resources_can_only_be_cleaned(self):
        def action(lease,packet,end,fake):
            fake.unknown=True
            with self.assertRaises(ValueError):stage_material_archive(packet,b'{}',lease,execution_deadline=end)
            self.assertTrue(lease['creation_unknown']);self.assertTrue(lease['closed']);self.assertEqual(fake.uploads,0)
            with self.assertRaises(ValueError):stage_material_archive(packet,b'{}',lease,execution_deadline=end)
            self.assertTrue(cleanup_material_volume(lease,deadline=end))
            self.assertIsNone(fake.volume);self.assertIsNone(fake.stager)
            self.assertFalse(owner.seal_xarray4493(lease)['cleanup_complete'])
        self.exercise(action)

    def test_volume_delete_failure_cannot_seal(self):
        def action(lease,packet,end,fake):
            stage_material_archive(packet,b'{}',lease,execution_deadline=end);fake.remove_fails=True
            self.assertFalse(owner.seal_xarray4493(lease)['cleanup_complete'])
            self.assertFalse(owner.xarray4493_owner_is_sealed(lease));self.assertIsNotNone(fake.volume)
            fake.remove_fails=False
        self.exercise(action)

    def test_four_independent_guest_intents_remain_available_and_fifth_is_refused(self):
        def action(lease,packet,end,fake):
            stage_material_archive(packet,b'{}',lease,execution_deadline=end)
            for number in range(4):
                name=XARRAY4493.name_prefix+f'{number:032x}'
                owner.begin_container(lease,name,Path(lease['directory'])/'inputs','sha256:'+packet.sha256,pins=XARRAY4493)
                value={'Id':f'{number+1:064x}','Name':'/'+name,'Created':'2026-12-12T00:00:00Z',
                    'Image':'sha256:'+packet.sha256,'Config':{'Image':XARRAY4493.image,
                    'Labels':{'org.opencontainers.image.version':'22.04',XARRAY4493.label:lease['owner']}}}
                owner.confirm_container(lease,name,value,pins=XARRAY4493)
                with self.assertRaises(ValueError):owner.begin_container(lease,XARRAY4493.name_prefix+'f'*32,
                    Path(lease['directory'])/'inputs','sha256:'+packet.sha256,pins=XARRAY4493)
                lease['containers'][-1]['removed']=True
            with self.assertRaises(ValueError):owner.begin_container(lease,XARRAY4493.name_prefix+'f'*32,
                Path(lease['directory'])/'inputs','sha256:'+packet.sha256,pins=XARRAY4493)
            self.assertEqual(len(lease['containers']),4);self.assertEqual(fake.uploads,1)
            self.assertTrue(owner.seal_xarray4493(lease)['cleanup_complete'])
        self.exercise(action)

    def test_ready_without_confirmed_stager_identity_is_invalid(self):
        from agent.evaluation.native_xarray4493.material_volume import validate_transport
        def action(lease,packet,end,fake):
            stage_material_archive(packet,b'{}',lease,execution_deadline=end)
            changed=deepcopy(lease);changed['material_transport']['stager'].update(id=None,identity=None)
            self.assertFalse(validate_transport(changed))
        self.exercise(action)

    def test_kernel_pid_cannot_contradict_never_started_stager(self):
        from agent.evaluation.native_xarray4493.material_volume_contract import assess_stager
        def action(lease,packet,end,fake):
            stage_material_archive(packet,b'{}',lease,execution_deadline=end)
            record=lease['material_transport'];value=deepcopy(record['stager']['identity'])
            value['State']={'Status':'created','Running':False,'Pid':0,'StartedAt':'0001-01-01T00:00:00Z'}
            self.assertTrue(assess_stager(value,lease['owner'],record['stager']['image_id'],record['volume_identity'])['ok'])
            value['State']['Pid']=42
            self.assertFalse(assess_stager(value,lease['owner'],record['stager']['image_id'],record['volume_identity'])['ok'])
        self.exercise(action)

    def test_foreign_stager_is_never_deleted_and_no_upload_occurs(self):
        def action(lease,packet,end,fake):
            fake.foreign=True
            with self.assertRaises(ValueError):stage_material_archive(packet,b'{}',lease,execution_deadline=end)
            original=deepcopy(fake.stager)
            with self.assertRaises(ValueError):cleanup_material_volume(lease,deadline=end)
            self.assertEqual(fake.stager,original);self.assertEqual(fake.uploads,0)
        fake=self.exercise(action)
        self.assertEqual(fake.stager['Config']['Labels'][OWNER],'f'*32)
        self.assertIsNotNone(fake.volume)

    def test_changed_volume_metadata_is_not_deleted(self):
        def action(lease,packet,end,fake):
            stage_material_archive(packet,b'{}',lease,execution_deadline=end)
            fake.volume['Driver']='nfs';original=deepcopy(fake.volume)
            self.assertFalse(owner.seal_xarray4493(lease)['cleanup_complete'])
            self.assertEqual(fake.volume,original)
            fake.volume['Driver']='local'
        self.exercise(action)

    def test_volume_cannot_disappear_from_attempted_inventory_while_ready(self):
        from agent.evaluation.native_xarray4493.material_volume import validate_transport
        def action(lease,packet,end,fake):
            stage_material_archive(packet,b'{}',lease,execution_deadline=end)
            changed=deepcopy(lease);changed['material_transport']['volume_attempted']=False
            self.assertFalse(validate_transport(changed))
        self.exercise(action)

    def test_saved_ready_journal_recovers_only_owned_volume_without_execution_authority(self):
        def action(lease,packet,end,fake):
            stage_material_archive(packet,b'{}',lease,execution_deadline=end)
            directory=Path(lease['directory']);journal=(directory/'lease.json').read_bytes()
            volume=deepcopy(fake.volume)
            self.assertEqual(owner.recover(directory,pins=XARRAY4493)['status'],'OWNER_ACTIVE')
            # A new ordinary recovery directory models a saved post-crash DATA snapshot.
            recovery=directory.parent/'recovery';recovery.mkdir();(recovery/'lease-owner.lock').write_bytes(b'1')
            saved=json.loads(journal);saved['directory']=str(recovery)
            (recovery/'lease.json').write_text(json.dumps(saved),encoding='utf-8')
            report=owner.recover(recovery,pins=XARRAY4493)
            self.assertEqual(report['status'],'CLEANED');self.assertFalse(report['restart_permitted'])
            self.assertIsNone(fake.volume)
            loaded=json.loads((recovery/'lease.json').read_bytes())
            self.assertTrue(loaded['closed']);self.assertTrue(loaded['cleanup_complete'])
            self.assertNotIn('terminal_seal',loaded)
            fake.volume=volume  # Restore the original owner's independent fake fixture.
        self.exercise(action)


if __name__=='__main__':unittest.main()
