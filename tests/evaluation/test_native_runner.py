"""Concrete native admission rejects unknown runners and unreviewed profiles."""
import unittest
from agent.evaluation.native_runner import NativeAdmission,NativeRequestsRunner
from agent.evaluation.native_graph import native_graph_factory
from tests.evaluation import test_native_result as fixtures


class NativeAdmissionTests(unittest.TestCase):
    def test_general_boolean_or_duck_typed_runner_cannot_gain_native_admission(self):
        class Fake:
            def permits(self,*args):return True
            def run(self,*args):raise AssertionError('not run')
        for runner in (True,object(),Fake()):
            with self.subTest(runner=type(runner).__name__),self.assertRaises(ValueError):NativeAdmission(runner)

    def test_unreviewed_spec_is_rejected_before_any_native_path_or_resource_work(self):
        data=fixtures.NativeResultTests();data.setUp()
        with self.assertRaisesRegex(ValueError,'Fixed Requests spec'):
            NativeRequestsRunner(data.spec,None,baseline_root='unused',generation_root='unused',
                control_root='unused',runtime_root='unused',wheel_directory='unused',wheel_manifest='unused',
                test_patch=b'',lease={},owner_root='unused')

    def test_graph_factory_does_not_accept_the_old_or_generic_runner(self):
        with self.assertRaises(ValueError):native_graph_factory(object(),None,None,None)

    def test_sealable_admission_ignores_instance_override_and_preserves_legacy_none(self):
        from agent.evaluation.native_flask5063_runner import NativeFlask5063Runner
        from agent.evaluation.native_flask_runner import NativeFlaskRunner
        from agent.evaluation.native_pytest_runner import NativePytestRunner
        from agent.evaluation.native_seaborn_runner import NativeSeabornRunner
        from agent.evaluation.native_sympy14308_runner import NativeSympy14308Runner
        from agent.evaluation.native_xarray4493_runner import NativeXarray4493Runner

        for legacy_type in (NativeRequestsRunner, NativeFlaskRunner, NativePytestRunner, NativeSeabornRunner):
            with self.subTest(legacy=legacy_type.__name__):
                runner = object.__new__(legacy_type)
                self.assertIsNone(NativeAdmission(runner).finalize_resources(runner, '.'))

        for sealable_type, profile in (
            (NativeFlask5063Runner, 'flask5063'),
            (NativeSympy14308Runner, 'sympy14308'),
            (NativeXarray4493Runner, 'xarray4493'),
        ):
            with self.subTest(sealable=sealable_type.__name__):
                class Subclass(sealable_type):
                    pass
                with self.assertRaises(ValueError):
                    NativeAdmission(object.__new__(Subclass))
                runner = object.__new__(sealable_type)
                admission = NativeAdmission(runner)
                # Swapping runner to a non-sealable object still fails closed with profile UNKNOWN.
                self.assertEqual(
                    admission.finalize_resources(object(), '.'),
                    {'profile': profile, 'status': 'UNKNOWN', 'code': 'owner_identity_changed'},
                )

    def test_agent_state_accepts_reviewed_native_seal_profiles_only(self):
        from agent.graph import AgentState

        for profile in ('xarray4493', 'flask5063', 'sympy14308'):
            with self.subTest(profile=profile):
                cleaned = AgentState(
                    native_resource_seal={'profile': profile, 'status': 'CLEANED', 'code': 'owner_sealed'}
                )
                self.assertEqual(cleaned.native_resource_seal['profile'], profile)
                unknown = AgentState(
                    native_resource_seal={'profile': profile, 'status': 'UNKNOWN', 'code': 'owner_identity_changed'}
                )
                self.assertEqual(unknown.native_resource_seal['status'], 'UNKNOWN')

        for bad_profile in ('', 'pytest', 'requests', 'flask', 'unknown', 'x' * 64):
            with self.subTest(bad_profile=bad_profile), self.assertRaises(ValueError):
                AgentState(native_resource_seal={'profile': bad_profile, 'status': 'CLEANED', 'code': 'owner_sealed'})

    def test_sealable_admission_missing_generation_root_fails_closed(self):
        from agent.evaluation.native_flask5063_runner import NativeFlask5063Runner
        from agent.evaluation.native_sympy14308_runner import NativeSympy14308Runner
        from agent.evaluation.native_xarray4493_runner import NativeXarray4493Runner

        for sealable_type, profile in (
            (NativeFlask5063Runner, 'flask5063'),
            (NativeSympy14308Runner, 'sympy14308'),
            (NativeXarray4493Runner, 'xarray4493'),
        ):
            with self.subTest(sealable=sealable_type.__name__):
                runner = object.__new__(sealable_type)
                admission = NativeAdmission(runner)
                self.assertEqual(
                    admission.finalize_resources(runner, '.'),
                    {'profile': profile, 'status': 'UNKNOWN', 'code': 'owner_identity_changed'},
                )

    def test_reviewed_seal_profiles_match_sealable_runner_registry(self):
        from agent.evaluation.native_generic_runner import REVIEWED_RUNNER_PROFILES
        from agent.evaluation.native_runner import (
            REVIEWED_NATIVE_SEAL_PROFILES,
            _sealable_native_runner_profiles,
        )

        registered = set(_sealable_native_runner_profiles().values()) | {
            key for key, profile in REVIEWED_RUNNER_PROFILES.items() if profile.pins.terminal_sealable
        }
        self.assertEqual(registered, REVIEWED_NATIVE_SEAL_PROFILES)


if __name__=='__main__':unittest.main()
