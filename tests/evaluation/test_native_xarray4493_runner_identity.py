"""Public identity binds the actual implementations behind runtime facades."""
import hashlib
import inspect
from pathlib import Path
import time
import unittest


class XarrayRunnerIdentityTests(unittest.TestCase):
    def test_public_runtime_record_and_contract_implementations_are_bound(self):
        from agent.evaluation.native_xarray4493_runner import runner_identity
        from agent.runtime.trajectory import AuditStatus,RunRecord
        from agent.graph import create_workflow_graph
        from agent.evaluation.native_runner import NativeAdmission
        from agent.evaluation.native_nontls_lease import seal_xarray4493
        project=Path(__file__).resolve().parents[2]
        identity=runner_identity(execution_deadline=time.monotonic()+30)
        for public_type in (RunRecord,AuditStatus,create_workflow_graph,NativeAdmission,seal_xarray4493):
            with self.subTest(public_type=public_type.__name__,module=public_type.__module__):
                source=inspect.getsourcefile(public_type)
                self.assertIsNotNone(source,'Actual public implementation source must be available')
                path=Path(source).resolve()
                name=path.relative_to(project).as_posix()
                self.assertTrue(name in identity,'Unbound public implementation: '+name)
                self.assertEqual(identity[name],hashlib.sha256(path.read_bytes()).hexdigest())


if __name__=='__main__':unittest.main(verbosity=2)
