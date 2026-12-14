"""Public DATA ownership contracts; no Docker or native task execution."""
from copy import deepcopy
import tempfile
from pathlib import Path, PureWindowsPath
import json
import time
import unittest
from unittest.mock import patch
from agent.evaluation import native_nontls_lease as ownership
from agent.evaluation.native_nontls_profile import XARRAY4493
from agent.evaluation.native_xarray4493.material_volume import validate_transport, new_transport
from agent.evaluation.native_xarray4493.material_volume_contract import OWNER,TASK,matches_reader_mounts


class XarrayVolumeTests(unittest.TestCase):
    def test_exact_readonly_volume_and_desktop_bind_declarations(self):
        owner='a'*32
        name='swe-xarray4493-material-'+owner
        volume={'Name':name,'CreatedAt':'2026-12-12T00:00:00Z','Driver':'local','Scope':'local',
                'Options':None,'Mountpoint':'/var/lib/docker/volumes/'+name+'/_data',
                'Labels':{OWNER:owner,TASK:XARRAY4493.task_id}}
        expected=PureWindowsPath('D:/project/private/input')
        alias='/run/desktop/mnt/host/d/project/private/input'
        observed={'Mounts':[
            {'Type':'volume','Name':name,'Source':volume['Mountpoint'],'Destination':'/materials',
             'Driver':'local','RW':False,'Propagation':''},
            {'Type':'bind','Source':alias,'Destination':'/trusted','RW':False,'Propagation':'rprivate'}],
            'HostConfig':{'Mounts':[
                {'Type':'volume','Source':name,'Target':'/materials','ReadOnly':True,'VolumeOptions':{'NoCopy':True}},
                {'Type':'bind','Source':alias,'Target':'/trusted','ReadOnly':True}]}}
        self.assertTrue(matches_reader_mounts(observed,expected,volume,owner))
        mutations=(
            ('Mounts',0,'RW',True),('Mounts',0,'Source',volume['Mountpoint']+'/other'),
            ('Mounts',1,'Source',alias+'-foreign'),('Mounts',1,'Propagation','shared'),
            ('HostConfig',0,'ReadOnly',False),('HostConfig',0,'VolumeOptions',{'NoCopy':False}),
            ('HostConfig',1,'BindOptions',{'Propagation':'rshared'}),
        )
        for top,row,field,value in mutations:
            changed=deepcopy(observed)
            mounts=changed[top] if top=='Mounts' else changed[top]['Mounts']
            mounts[row][field]=value
            with self.subTest(top=top,field=field):
                self.assertFalse(matches_reader_mounts(changed,expected,volume,owner))
        self.assertFalse(matches_reader_mounts(observed,expected,volume,'b'*32))

    def test_singleton_transport_is_separate_from_four_guest_rows(self):
        with tempfile.TemporaryDirectory() as temporary:
            with ownership.lease_owner(Path(temporary)/'owner',pins=XARRAY4493,
                    execution_deadline=time.monotonic()+120) as lease:
                record=new_transport(lease)
                self.assertEqual(lease['containers'],[])
                self.assertEqual(lease['schema_version'],2)
                self.assertEqual(record['phase'],'INTENT')
                self.assertTrue(validate_transport(lease))
                with self.assertRaisesRegex(ValueError,'singleton'):new_transport(lease)
                self.assertEqual(len(lease['containers']),0)

    def test_unknown_schema_and_foreign_owner_are_not_valid_transport(self):
        with tempfile.TemporaryDirectory() as temporary:
            with ownership.lease_owner(Path(temporary)/'owner',pins=XARRAY4493,
                    execution_deadline=time.monotonic()+120) as lease:
                new_transport(lease)
                for field,bad in [('schema_version',3),('owner','a'*32)]:
                    value=deepcopy({k:v for k,v in lease.items() if not k.startswith('_')})
                    value[field]=bad
                    with self.subTest(field=field):self.assertFalse(validate_transport(value))

    def test_unknown_transport_schema_recovery_refuses_before_any_rpc(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory=Path(temporary)/'owner'
            with ownership.lease_owner(directory,pins=XARRAY4493,
                    execution_deadline=time.monotonic()+120) as lease:new_transport(lease)
            path=directory/'lease.json';saved=json.loads(path.read_bytes());saved['schema_version']=3
            path.write_text(json.dumps(saved),encoding='utf-8')
            with patch.object(ownership,'command',side_effect=AssertionError('foreign schema RPC')):
                self.assertEqual(ownership.recover(directory,pins=XARRAY4493)['status'],'UNKNOWN')

    def test_runner_identity_covers_the_archive_and_actual_transport_sources(self):
        import hashlib
        from agent.evaluation.native_xarray4493_runner import runner_identity
        identity=runner_identity(execution_deadline=time.monotonic()+30)
        project=Path(__file__).resolve().parents[2]
        for name in ('archive.py','material_volume.py','material_volume_contract.py','material_volume_command.py'):
            relative='agent/evaluation/native_xarray4493/'+name
            self.assertEqual(identity.get(relative),hashlib.sha256((project/relative).read_bytes()).hexdigest())


if __name__=='__main__':unittest.main()
