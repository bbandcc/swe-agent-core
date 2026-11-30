"""One fixed cooperative Pytest observation; original absolute end required."""
from agent.evaluation import native_nontls_container as _shared
from agent.evaluation.native_nontls_profile import PYTEST9359


def expected_container(value,inputs,owner,local_id):
    return _shared.expected_container(value,inputs,owner,local_id,pins=PYTEST9359)


def observe(prepared,lease,*,execution_deadline,timeout_seconds=300):
    return _shared.observe(prepared,lease,pins=PYTEST9359,
        execution_deadline=execution_deadline,timeout_seconds=timeout_seconds)
