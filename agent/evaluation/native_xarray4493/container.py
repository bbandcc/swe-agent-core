"""Fixed Xarray lifecycle wrapper; execution never grants graph admission."""
from agent.evaluation import native_nontls_container as _shared
from agent.evaluation import native_nontls_lease as _owner
from agent.evaluation.native_nontls_profile import XARRAY4493


def expected_container(value,inputs,owner,local_id,*,prepared):
    """Compare case inputs and the independently prepared material root."""
    from .execution import PreparedXarrayExecution
    if type(prepared) is not PreparedXarrayExecution:return False
    try:
        materials=_owner.ordinary(prepared.materials,pins=XARRAY4493)
        case_inputs=_owner.ordinary(inputs,pins=XARRAY4493)
        if not case_inputs.is_dir():return False
        return _shared.expected_container(value,case_inputs,owner,local_id,pins=XARRAY4493,materials_root=materials)
    except (OSError,ValueError,TypeError,AttributeError):return False


def observe(prepared,lease,*,execution_deadline,timeout_seconds=360):
    return _shared.observe(prepared,lease,pins=XARRAY4493,execution_deadline=execution_deadline,timeout_seconds=timeout_seconds)


def lease_owner(directory,*,execution_deadline):
    return _owner.lease_owner(directory,pins=XARRAY4493,execution_deadline=execution_deadline)


def recover_xarray4493(directory,*,timeout_seconds=30):
    return _owner.recover(directory,pins=XARRAY4493,timeout_seconds=timeout_seconds)
