"""One fixed cooperative Seaborn observation; original absolute end required."""
from agent.evaluation import native_nontls_container as _shared
from agent.evaluation.native_nontls_profile import SEABORN3010


def expected_container(value,inputs,owner,local_id):
    return _shared.expected_container(value,inputs,owner,local_id,pins=SEABORN3010)


def observe(prepared,lease,*,execution_deadline=None,timeout_seconds=300):
    return _shared.observe(prepared,lease,pins=SEABORN3010,
        execution_deadline=execution_deadline,timeout_seconds=timeout_seconds)
