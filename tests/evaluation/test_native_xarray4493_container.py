"""Fixed Xarray parent isolation and mount gates, with no Docker dispatch."""
from pathlib import Path
import tempfile
import time
import unittest
from copy import deepcopy
from unittest.mock import patch
from agent.evaluation.native_xarray4493.container import expected_container, observe
from agent.evaluation.native_nontls_profile import XARRAY4493
from agent.evaluation import native_nontls_lease as owner

class Xarray4493ContainerTests(unittest.TestCase):
    def mount_fixture(self, root):
        """Mount-schema data only; this fixture does not admit execution."""
        from agent.evaluation.native_xarray4493.candidate import PreparedXarray4493Candidate, fixed_policy
        from agent.evaluation.native_xarray4493.execution import PreparedXarrayExecution
        candidate=PreparedXarray4493Candidate(root/'prepared',root/'baseline',None,fixed_policy(),
            'a'*64,'b'*64,'c'*64,'d'*64)
        prepared=PreparedXarrayExecution(candidate,time.monotonic()+120,'e'*64,'f'*64,'0'*64)
        inputs=root/'owner/case/inputs';inputs.mkdir(parents=True)
        materials=prepared.materials;materials.mkdir(parents=True)
        image_id='sha256:'+'a'*64
        value={'Image':image_id,'HostConfig':{'NetworkMode':'none','ReadonlyRootfs':True,'Privileged':False,
            'PidMode':'','IpcMode':'private','PidsLimit':64,'Memory':1073741824,'MemorySwap':1073741824,
            'NanoCpus':1000000000,'Tmpfs':{'/work':'noexec,nosuid,nodev,size=256m,uid=65534,gid=65534,mode=700'},
            'LogConfig':{'Type':'none'},'SecurityOpt':['no-new-privileges'],'CapDrop':['ALL']},
            'Config':{'Image':XARRAY4493.image,'User':'65534:65534','WorkingDir':'/',
                'Entrypoint':[XARRAY4493.python],'Cmd':['-I','-S','-B','/trusted/shim.py'],
                'Labels':{'org.opencontainers.image.version':'22.04',XARRAY4493.label:'owner'}},
            'Mounts':[{'Type':'bind','RW':False,'Source':str(p.resolve()),'Destination':target,'Propagation':'rprivate'}
                for p,target in ((inputs,'/trusted'),(materials,'/materials'))]}
        return prepared,inputs,value,image_id

    def test_pandas_mount_is_exclusive_and_exact(self):
        from agent.evaluation.native_nontls_container import expected_container as matches
        from agent.evaluation.native_nontls_profile import CANONICAL_NOTLS_PROFILES, XARRAY4094
        with tempfile.TemporaryDirectory() as t:
            prepared, inputs, value, image_id = self.mount_fixture(Path(t).resolve())
            root = prepared.materials
            value['Mounts'][1]['Destination'] = '/trusted-pandas'
            for pins in CANONICAL_NOTLS_PROFILES:
                value['HostConfig'].update(Memory=pins.memory_bytes, MemorySwap=pins.memory_bytes,
                    PidsLimit=pins.pids_limit, Tmpfs=dict([pins.tmpfs_spec.split(':', 1)]))
                value['Config'].update(Image=pins.image, Entrypoint=[pins.python],
                    Labels={'org.opencontainers.image.version':'22.04', pins.label:'owner'})
                with self.subTest(profile=pins.key):
                    self.assertEqual(matches(value, inputs, 'owner', image_id, pins=pins,
                                             pandas_root=root), pins is XARRAY4094)
                if pins is XARRAY4094:
                    self.assertFalse(matches(value, inputs, 'owner', image_id, pins=pins))
                    for field, bad in [('Propagation','shared'), ('Type','volume'), ('RW',True),
                                       ('Source',str(inputs)), ('Destination','/materials'), ('Mode','ro,noexec')]:
                        changed = deepcopy(value)
                        changed['Mounts'][1][field] = bad
                        self.assertFalse(matches(changed, inputs, 'owner', image_id, pins=pins,
                                                 pandas_root=root), field)

    def test_xarray_parent_requires_gigabyte_and_two_exact_readonly_mounts(self):
        with tempfile.TemporaryDirectory() as t:
            prepared,inputs,value,image_id=self.mount_fixture(Path(t))
            self.assertTrue(expected_container(value,inputs,'owner',image_id,prepared=prepared))
            for field in ('Memory','MemorySwap'):
                changed=deepcopy(value);changed['HostConfig'][field]=536870912
                self.assertFalse(expected_container(changed,inputs,'owner',image_id,prepared=prepared))
            for index in (0,1):
                changed=deepcopy(value);changed['Mounts'][index]['RW']=True
                self.assertFalse(expected_container(changed,inputs,'owner',image_id,prepared=prepared))
            changed=deepcopy(value);changed['Mounts'].pop()
            self.assertFalse(expected_container(changed,inputs,'owner',image_id,prepared=prepared))

    def test_foreign_material_rejects_before_any_rpc_and_deadline_is_required(self):
        with tempfile.TemporaryDirectory() as t:
            end=time.monotonic()+120
            with owner.lease_owner(Path(t)/'owner',pins=XARRAY4493,execution_deadline=end) as lease:
                with patch('subprocess.run',side_effect=AssertionError('no RPC')):
                    result=observe(object(),lease,execution_deadline=end)
                self.assertEqual(result['status'],'REJECTED')
                self.assertFalse(result['execution_started']);self.assertTrue(result['cleanup_complete'])

    def test_material_root_is_bound_to_prepared_not_case_sibling_or_foreign_path(self):
        with tempfile.TemporaryDirectory() as t:
            prepared,inputs,value,image_id=self.mount_fixture(Path(t))
            for root in (inputs.parent/'materials',Path(t)/'foreign-materials'):
                root.mkdir();changed=deepcopy(value);changed['Mounts'][1]['Source']=str(root.resolve())
                self.assertFalse(expected_container(changed,inputs,'owner',image_id,prepared=prepared))
            self.assertFalse(expected_container(value,inputs,'owner',image_id,prepared=str(prepared.materials)))
            other_inputs=Path(t)/'other-inputs';other_inputs.mkdir()
            self.assertFalse(expected_container(value,other_inputs,'owner',image_id,prepared=prepared))

    def test_extra_duplicate_or_nonprivate_material_mount_refuses(self):
        with tempfile.TemporaryDirectory() as t:
            prepared,inputs,value,image_id=self.mount_fixture(Path(t))
            for variant in ('extra','duplicate','propagation','rw'):
                changed=deepcopy(value)
                if variant=='extra':changed['Mounts'].append({**changed['Mounts'][1],'Destination':'/extra'})
                elif variant=='duplicate':changed['Mounts'][1]['Destination']='/trusted'
                elif variant=='propagation':changed['Mounts'][1]['Propagation']='rshared'
                else:changed['Mounts'][1]['RW']=True
                with self.subTest(variant=variant):
                    self.assertFalse(expected_container(changed,inputs,'owner',image_id,prepared=prepared))

    def test_linked_material_root_refuses_without_following_alias(self):
        import os
        with tempfile.TemporaryDirectory() as t:
            prepared,inputs,value,image_id=self.mount_fixture(Path(t))
            outside=Path(t)/'outside';outside.mkdir();prepared.materials.rmdir()
            if os.name=='nt':
                import _winapi
                _winapi.CreateJunction(str(outside),str(prepared.materials))
            else:prepared.materials.symlink_to(outside,target_is_directory=True)
            try:self.assertFalse(expected_container(value,inputs,'owner',image_id,prepared=prepared))
            finally:
                prepared.materials.rmdir() if os.name=='nt' else prepared.materials.unlink()

    def test_explicit_material_parameter_cannot_change_old_three_profiles(self):
        from agent.evaluation import native_nontls_container as shared
        from agent.evaluation.native_nontls_profile import FLASK4045,PYTEST9359,SEABORN3010
        with tempfile.TemporaryDirectory() as t:
            prepared,inputs,value,image_id=self.mount_fixture(Path(t))
            for pins in (FLASK4045,PYTEST9359,SEABORN3010):
                changed=deepcopy(value)
                changed['HostConfig'].update(Memory=536870912,MemorySwap=536870912,
                    Tmpfs={'/tmp':'rw,nosuid,nodev,noexec,size=256m'})
                changed['Config'].update(Image=pins.image,
                    Labels={'org.opencontainers.image.version':'22.04',pins.label:'owner'})
                changed['Mounts']=changed['Mounts'][:1]
                with self.subTest(profile=pins.key):
                    self.assertTrue(shared.expected_container(changed,inputs,'owner',image_id,pins=pins))
                    self.assertFalse(shared.expected_container(changed,inputs,'owner',image_id,pins=pins,
                                                               materials_root=prepared.materials))
