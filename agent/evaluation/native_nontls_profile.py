"""Three frozen NoTLS identities; these data are not execution admission."""
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class _NoTlsPins:
    key: str
    task_id: str
    image: str
    label: str
    name_prefix: str
    python: str
    guest_argv: tuple[str, ...]
    case_limit_seconds: int
    lease_limit_seconds: int = 600


FLASK4045 = _NoTlsPins(
    'flask', 'pallets__flask-4045',
    'swebench/sweb.eval.x86_64.pallets_1776_flask-4045@sha256:431573fcf066022cec6e296bdb1105b5135283a3ebdf13b9ad1bd1859580a7c0',
    'swe.flask-candidate.owner', 'swe-flask-candidate-',
    '/opt/miniconda3/envs/testbed/bin/python', ('-I', '-B', '/trusted/guest.py'), 150,
)
PYTEST9359 = _NoTlsPins(
    'pytest', 'pytest-dev__pytest-9359',
    'swebench/sweb.eval.x86_64.pytest-dev_1776_pytest-9359@sha256:05b6b341a6dd4a1ac65c2e2e2bf01f908cd0f6e1865c4a57e3f473be5bf5ba5c',
    'swe.pytest-candidate.owner', 'swe-pytest-candidate-',
    '/opt/miniconda3/envs/testbed/bin/python', ('-I', '-S', '-B', '/trusted/guest.py'), 300,
)

SEABORN3010 = _NoTlsPins(
    'seaborn', 'mwaskom__seaborn-3010',
    'swebench/sweb.eval.x86_64.mwaskom_1776_seaborn-3010@sha256:9f0f58e6cdffc87de2276e55d2f878155d52bfe403d7621d52f3d39c12b3deda',
    'swe.seaborn-candidate.owner', 'swe-seaborn-candidate-',
    '/opt/miniconda3/envs/testbed/bin/python', ('-I', '-S', '-B', '/trusted/guest.py'), 300,
)


def canonical_pins(pins: object) -> _NoTlsPins:
    if pins is not FLASK4045 and pins is not PYTEST9359 and pins is not SEABORN3010:
        raise ValueError('canonical_nontls_profile_required')
    return pins
