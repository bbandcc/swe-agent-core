"""Cooperative Seaborn claims are data, never execution admission."""
import copy
import hashlib
from pathlib import Path
import tempfile
import time
import unittest
from agent.evaluation.native_seaborn.candidate import PreparedSeabornCandidate
from agent.evaluation.native_seaborn.result import validate_guest
from agent.evaluation.native_seaborn.profile import PINS


class SeabornGuestDataTests(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup)
        self.prepared=PreparedSeabornCandidate(Path(temporary.name).resolve(),None,None,None,'a'*64,'b'*64,'c'*64,'d'*64)
        file=self.prepared.inputs/'candidate/seaborn/__init__.py'
        file.parent.mkdir(parents=True);file.write_bytes(b'# synthetic source\n')
        origins={'seaborn':{'path':'/tmp/work/seaborn/__init__.py','sha256':hashlib.sha256(file.read_bytes()).hexdigest()}}
        self.guest={'phase':'completed','candidate_import_verified':True,'cleanup_children':True,
            'source_unchanged':True,'remaining_namespace_pids':[],'candidate_sha256':'a'*64,
            'environment_sha256':'b'*64,'exit_code':0,'native_log':'synthetic',
            'origin_before':origins,'origin_after':copy.deepcopy(origins),'image_dependencies':dict(PINS),
            'seaborn_version':'0.12.1.dev0','numpy_abi':16777225,'matplotlib_backend':'agg',
            'numerical_origins':{n:'/opt/miniconda3/envs/testbed/lib/python3.9/site-packages/'+n+'/__init__.py'
                for n in ('numpy','pandas','matplotlib','scipy')}}
        self.end=time.monotonic()+30

    def test_complete_fixed_data_are_accepted_without_execution(self):
        validate_guest(self.prepared,self.guest,execution_deadline=self.end)

    def test_incomplete_lifecycle_binary_abi_or_dependency_drift_refuses(self):
        for name,value in {'source_unchanged':False,'remaining_namespace_pids':[2],'exit_code':True,
                'candidate_sha256':'e'*64,'phase':'test','numpy_abi':True,
                'seaborn_version':'0','image_dependencies':{},'matplotlib_backend':'qt'}.items():
            with self.subTest(name=name),self.assertRaises(ValueError):
                guest=copy.deepcopy(self.guest);guest[name]=value
                validate_guest(self.prepared,guest,execution_deadline=self.end)

    def test_source_bytes_and_numerical_origins_cannot_come_from_work_or_testbed(self):
        for fault in ('source','digest','numerical','missing','escape'):
            with self.subTest(fault=fault),self.assertRaises(ValueError):
                guest=copy.deepcopy(self.guest)
                if fault=='source':guest['origin_after']['seaborn']['path']='/testbed/seaborn/__init__.py'
                elif fault=='digest':guest['origin_after']['seaborn']['sha256']='0'*64
                elif fault=='numerical':guest['numerical_origins']['numpy']='/tmp/work/numpy/__init__.py'
                elif fault=='missing':del guest['numerical_origins']['scipy']
                else:guest['numerical_origins']['numpy']='/opt/miniconda3/envs/testbed/lib/python3.9/site-packages/../numpy.py'
                validate_guest(self.prepared,guest,execution_deadline=self.end)

    def test_expired_input_is_rejected(self):
        with self.assertRaisesRegex(ValueError,'seaborn_data_deadline'):
            validate_guest(self.prepared,self.guest,execution_deadline=time.monotonic()-1)
