"""Fixed Flask public container seam over the closed NoTLS lifecycle."""
import subprocess
import time
from agent.evaluation import native_nontls_container as _shared
from agent.evaluation.native_nontls_profile import FLASK4045

def expected_container(value,inputs,owner,local_id):
    return _shared.expected_container(value,inputs,owner,local_id,pins=FLASK4045)

def observe(prepared,lease,*,timeout_seconds=150,execution_deadline=None):
    return _shared.observe(prepared,lease,pins=FLASK4045,timeout_seconds=timeout_seconds,
        execution_deadline=execution_deadline)
