"""Fixed cooperative Seaborn materials and owner; no graph or financial slot."""
from .candidate import PreparedSeabornCandidate,fixed_policy,prepare_candidate,validate_candidate_inputs
from .export import materialize_export
from .view import publish_view

from agent.evaluation import native_nontls_lease as _lease
from agent.evaluation.native_nontls_profile import SEABORN3010


def lease_owner(directory,*,timeout_seconds=300):
    return _lease.lease_owner(directory,pins=SEABORN3010,timeout_seconds=timeout_seconds)


def recover_seaborn(directory,*,timeout_seconds=30):
    return _lease.recover(directory,pins=SEABORN3010,timeout_seconds=timeout_seconds)
