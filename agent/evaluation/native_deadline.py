"""One-start bridge from an original monotonic deadline to durable epoch time.

The first clock read is the pre-handoff logical start W; later reads include
real monotonic elapsed time. The caller owns one start_run invocation and must
not reuse the bridge for another start or resume. This is not a general wall
clock or an execution admission object.

Reference mechanism: CPython Condition.wait_for establishes endtime once and
then subtracts the current monotonic clock. It does not implement this bridge:
https://github.com/python/cpython/blob/8c3f7946ec848ec16cf28418c0f984ecaa029541/Lib/threading.py
https://docs.python.org/3/library/time.html#time.monotonic
"""
from dataclasses import dataclass
import math
import time
from typing import Callable


@dataclass(frozen=True,slots=True)
class NativeDeadline:
    execution_deadline: float
    timeout_seconds: float
    deadline_at: float
    clock: Callable[[],float]


def _positive(value,name):
    if type(value) not in (int,float) or value<=0:
        raise ValueError('positive_finite_native_'+name+'_required')
    try:finite=math.isfinite(value)
    except OverflowError:finite=False
    if not finite:raise ValueError('positive_finite_native_'+name+'_required')
    return value


def bind_native_deadline(execution_deadline:float,*,monotonic=time.monotonic,wall_time=time.time)->NativeDeadline:
    _positive(execution_deadline,'deadline')
    if not callable(monotonic) or not callable(wall_time):raise ValueError('native_clock_sources_required')
    anchor=_positive(monotonic(),'monotonic');epoch=_positive(wall_time(),'epoch')
    remaining=execution_deadline-anchor
    if not 0<remaining<=1800:raise ValueError('bounded_original_native_deadline_required')
    deadline=epoch+remaining
    if not math.isfinite(deadline) or deadline<=epoch:raise ValueError('representable_native_deadline_required')
    first=True;previous=anchor;last_epoch=epoch;failed=False
    def clock():
        nonlocal first,previous,last_epoch,failed
        if failed:raise ValueError('native_deadline_clock_unusable')
        try:
            current=_positive(monotonic(),'monotonic')
            if current<previous:raise ValueError('native_monotonic_clock_regressed')
            if first and current>=execution_deadline:raise ValueError('native_deadline_expired_before_handoff')
            value=epoch if first else _positive(epoch+(current-anchor),'epoch')
            if value<last_epoch:raise ValueError('native_epoch_clock_regressed')
        except Exception:
            failed=True
            raise
        first=False;previous=current;last_epoch=value
        return value
    return NativeDeadline(execution_deadline,remaining,deadline,clock)
