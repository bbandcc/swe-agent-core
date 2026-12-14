"""Frozen NoTLS identities; these data are not execution admission."""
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
    memory_bytes: int = 536870912
    tmpfs_spec: str = '/tmp:rw,nosuid,nodev,noexec,size=256m'


FLASK4045 = _NoTlsPins(
    'flask', 'pallets__flask-4045',
    'swebench/sweb.eval.x86_64.pallets_1776_flask-4045@sha256:431573fcf066022cec6e296bdb1105b5135283a3ebdf13b9ad1bd1859580a7c0',
    'swe.flask-candidate.owner', 'swe-flask-candidate-',
    '/opt/miniconda3/envs/testbed/bin/python', ('-I', '-B', '/trusted/guest.py'), 150,
)
FLASK5063 = _NoTlsPins(
    'flask5063', 'pallets__flask-5063',
    'swebench/sweb.eval.x86_64.pallets_1776_flask-5063@sha256:e661f7a19d411a7b0c26e493fafbe145e3726672faec51ce7accfa269e99a164',
    'swe.flask5063-candidate.owner', 'swe-flask5063-candidate-',
    '/opt/miniconda3/envs/testbed/bin/python', ('-I', '-S', '-B', '/trusted/guest.py'), 150,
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
SYMPY14308 = _NoTlsPins(
    'sympy14308', 'sympy__sympy-14308',
    'swebench/sweb.eval.x86_64.scikit-learn_1776_scikit-learn-13496@sha256:50a7f61f8c04f76a665865e6431306d64e741a9447fb9ee23edfac0fad72e00a',
    'swe.sympy14308-candidate.owner', 'swe-sympy14308-candidate-',
    '/opt/miniconda3/envs/testbed/bin/python', ('-I', '-S', '-B', '/trusted/guest.py'), 220,
)


XARRAY4493 = _NoTlsPins(
    'xarray4493', 'pydata__xarray-4493',
    'swebench/sweb.eval.x86_64.pydata_1776_xarray-4493@sha256:91dbe578c878ea0e7ca979bcbefd7729c048d50e69965a5e6bb442450f1db3de',
    'swe.xarray4493-candidate.owner', 'swe-xarray4493-candidate-',
    '/opt/miniconda3/envs/testbed/bin/python', ('-I','-S','-B','/trusted/guest.py'), 360,
    lease_limit_seconds=1800,
    memory_bytes=1073741824,
    tmpfs_spec='/work:noexec,nosuid,nodev,size=256m,uid=65534,gid=65534,mode=700',
)


def canonical_pins(pins: object) -> _NoTlsPins:
    if not any(pins is profile for profile in (FLASK4045, FLASK5063, PYTEST9359, SEABORN3010, SYMPY14308, XARRAY4493)):
        raise ValueError('canonical_nontls_profile_required')
    return pins
