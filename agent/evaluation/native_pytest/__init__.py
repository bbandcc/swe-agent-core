"""Fixed Pytest9359 material and owner data; no candidate execution admission."""
from agent.evaluation import native_nontls_lease as _lease
from agent.evaluation.native_nontls_profile import PYTEST9359
from .candidate import PreparedPytestCandidate,fixed_policy,prepare_candidate,validate_candidate_inputs
from .export import materialize_export
from .view import publish_view


def lease_owner(directory,*,timeout_seconds=300):
    return _lease.lease_owner(directory,pins=PYTEST9359,timeout_seconds=timeout_seconds)


def recover_pytest(directory,*,timeout_seconds=30):
    return _lease.recover(directory,pins=PYTEST9359,timeout_seconds=timeout_seconds)
