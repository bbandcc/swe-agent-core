"""Refusal before any Docker operation or output allocation."""
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from agent.evaluation.native_xarray4493.material_volume_command import docker_call


class CommandBoundaryTests(unittest.TestCase):
    def test_expired_deadline_refuses_without_creating_capture_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            result=docker_call(['version'],directory=root,label='01-version',deadline=time.monotonic()-1)
            self.assertEqual(result.error_code,'DEADLINE')
            self.assertIsNone(result.returncode)
            self.assertEqual(list(root.iterdir()),[])


    def test_bad_configuration_refuses_without_dispatch_or_path_escape(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            for args,label in [(['system','prune'],'01-prune'),(['version'],'../escape'),(['version\0'],'01-version')]:
                with self.subTest(label=label):
                    result=docker_call(args,directory=root,label=label,deadline=time.monotonic()+10)
                    self.assertEqual(result.error_code,'CONFIGURATION')
                    self.assertIsNone(result.returncode)
            self.assertEqual(list(root.iterdir()),[])

    def test_launch_permission_error_is_structured_and_capture_streams_close(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            with patch('subprocess.Popen',side_effect=PermissionError('controlled launch denial')):
                result=docker_call(['version'],directory=root,label='01-version',deadline=time.monotonic()+10)
            self.assertEqual(result.error_code,'COMMAND_PermissionError')
            self.assertIsNone(result.returncode)
            for name in ['01-version.stdout','01-version.stderr']:
                target=root/name;renamed=root/(name+'.closed');target.rename(renamed)
                self.assertEqual(renamed.read_bytes(),b'')


if __name__=='__main__':unittest.main()
