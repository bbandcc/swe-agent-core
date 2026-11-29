"""Fixed Flask public owner seam over the closed NoTLS mechanical lifecycle."""
import subprocess
import time

from agent.evaluation import native_nontls_lease as _shared
from agent.evaluation.native_nontls_profile import FLASK4045

TASK = FLASK4045.task_id
IMAGE = FLASK4045.image
LABEL = FLASK4045.label
PYTHON = FLASK4045.python


def command(*args, timeout=10):
    return subprocess.run(['docker', *args], stdin=subprocess.DEVNULL,
        capture_output=True, shell=False, timeout=timeout)


def ordinary(path):
    return _shared.ordinary(path, pins=FLASK4045)


def save_lease(lease):
    return _shared.save_lease(lease, pins=FLASK4045)


def begin_container(lease, name, inputs, image_id):
    return _shared.begin_container(lease, name, inputs, image_id, pins=FLASK4045)


def confirm_container(lease, name, value):
    return _shared.confirm_container(lease, name, value, pins=FLASK4045)


def cleanup_flask(lease, *, final=False, deadline=None):
    return _shared.cleanup(lease, pins=FLASK4045, final=final, deadline=deadline)


def lease_owner(directory, *, timeout_seconds=300):
    return _shared.lease_owner(directory, pins=FLASK4045, timeout_seconds=timeout_seconds)


def recover_flask(directory, *, timeout_seconds=30):
    return _shared.recover(directory, pins=FLASK4045, timeout_seconds=timeout_seconds)
