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
    material_module: str | None = None
    prepared_type_name: str = 'PreparedGenericCandidate'
    runtime_module: str | None = None
    result_module: str | None = None
    gate_wait_seconds: int = 30
    memory_flag: str = '512m'
    pids_limit: int = 64
    terminal_sealable: bool = False


FLASK4045 = _NoTlsPins(
    'flask', 'pallets__flask-4045',
    'swebench/sweb.eval.x86_64.pallets_1776_flask-4045@sha256:431573fcf066022cec6e296bdb1105b5135283a3ebdf13b9ad1bd1859580a7c0',
    'swe.flask-candidate.owner', 'swe-flask-candidate-',
    '/opt/miniconda3/envs/testbed/bin/python', ('-I', '-B', '/trusted/guest.py'), 150,
    material_module='agent.evaluation.native_flask.candidate',
    prepared_type_name='PreparedFlaskCandidate',
    runtime_module='agent.evaluation.native_flask.runtime',
)
FLASK5063 = _NoTlsPins(
    'flask5063', 'pallets__flask-5063',
    'swebench/sweb.eval.x86_64.pallets_1776_flask-5063@sha256:e661f7a19d411a7b0c26e493fafbe145e3726672faec51ce7accfa269e99a164',
    'swe.flask5063-candidate.owner', 'swe-flask5063-candidate-',
    '/opt/miniconda3/envs/testbed/bin/python', ('-I', '-S', '-B', '/trusted/guest.py'), 150,
    material_module='agent.evaluation.native_flask5063.candidate',
    prepared_type_name='PreparedFlask5063Candidate',
    runtime_module='agent.evaluation.native_flask5063.runtime',
    result_module='agent.evaluation.native_flask5063.result',
    terminal_sealable=True,
)
PYTEST9359 = _NoTlsPins(
    'pytest', 'pytest-dev__pytest-9359',
    'swebench/sweb.eval.x86_64.pytest-dev_1776_pytest-9359@sha256:05b6b341a6dd4a1ac65c2e2e2bf01f908cd0f6e1865c4a57e3f473be5bf5ba5c',
    'swe.pytest-candidate.owner', 'swe-pytest-candidate-',
    '/opt/miniconda3/envs/testbed/bin/python', ('-I', '-S', '-B', '/trusted/guest.py'), 300,
    material_module='agent.evaluation.native_pytest.candidate',
    prepared_type_name='PreparedPytestCandidate',
    runtime_module='agent.evaluation.native_pytest.runtime',
    result_module='agent.evaluation.native_pytest.result',
)

SEABORN3010 = _NoTlsPins(
    'seaborn', 'mwaskom__seaborn-3010',
    'swebench/sweb.eval.x86_64.mwaskom_1776_seaborn-3010@sha256:9f0f58e6cdffc87de2276e55d2f878155d52bfe403d7621d52f3d39c12b3deda',
    'swe.seaborn-candidate.owner', 'swe-seaborn-candidate-',
    '/opt/miniconda3/envs/testbed/bin/python', ('-I', '-S', '-B', '/trusted/guest.py'), 300,
    material_module='agent.evaluation.native_seaborn.candidate',
    prepared_type_name='PreparedSeabornCandidate',
    runtime_module='agent.evaluation.native_seaborn.runtime',
    result_module='agent.evaluation.native_seaborn.result',
)
SYMPY14308 = _NoTlsPins(
    'sympy14308', 'sympy__sympy-14308',
    'swebench/sweb.eval.x86_64.scikit-learn_1776_scikit-learn-13496@sha256:50a7f61f8c04f76a665865e6431306d64e741a9447fb9ee23edfac0fad72e00a',
    'swe.sympy14308-candidate.owner', 'swe-sympy14308-candidate-',
    '/opt/miniconda3/envs/testbed/bin/python', ('-I', '-S', '-B', '/trusted/guest.py'), 220,
    material_module='agent.evaluation.native_sympy14308.candidate',
    prepared_type_name='PreparedSympy14308Candidate',
    runtime_module='agent.evaluation.native_sympy14308.runtime',
    result_module='agent.evaluation.native_sympy14308.result',
    terminal_sealable=True,
)


XARRAY4493 = _NoTlsPins(
    'xarray4493', 'pydata__xarray-4493',
    'swebench/sweb.eval.x86_64.pydata_1776_xarray-4493@sha256:91dbe578c878ea0e7ca979bcbefd7729c048d50e69965a5e6bb442450f1db3de',
    'swe.xarray4493-candidate.owner', 'swe-xarray4493-candidate-',
    '/opt/miniconda3/envs/testbed/bin/python', ('-I','-S','-B','/trusted/guest.py'), 360,
    lease_limit_seconds=1800,
    memory_bytes=1073741824,
    tmpfs_spec='/work:noexec,nosuid,nodev,size=256m,uid=65534,gid=65534,mode=700',
    material_module='agent.evaluation.native_xarray4493.execution',
    prepared_type_name='PreparedXarrayExecution',
    runtime_module='agent.evaluation.native_xarray4493.runtime',
    result_module='agent.evaluation.native_xarray4493.result',
    gate_wait_seconds=120,
    memory_flag='1g',
    terminal_sealable=True,
)


def _generic_pins(
    key: str,
    task_id: str,
    image: str,
    *,
    case_limit_seconds: int = 240,
    lease_limit_seconds: int = 1200,
    memory_bytes: int = 536870912,
    memory_flag: str = '512m',
) -> _NoTlsPins:
    return _NoTlsPins(
        key,
        task_id,
        image,
        f'swe.{key}-candidate.owner',
        f'swe-{key}-candidate-',
        '/opt/miniconda3/envs/testbed/bin/python',
        ('-I', '-S', '-B', '/trusted/guest.py'),
        case_limit_seconds,
        lease_limit_seconds=lease_limit_seconds,
        memory_bytes=memory_bytes,
        memory_flag=memory_flag,
        material_module='agent.evaluation.native_generic_candidate',
        prepared_type_name='PreparedGenericCandidate',
        runtime_module='agent.evaluation.native_generic_candidate',
        result_module='agent.evaluation.native_generic_candidate',
        terminal_sealable=True,
    )


SKLEARN13496 = _generic_pins(
    'sklearn13496', 'scikit-learn__scikit-learn-13496',
    'swebench/sweb.eval.x86_64.scikit-learn_1776_scikit-learn-13496@sha256:50a7f61f8c04f76a665865e6431306d64e741a9447fb9ee23edfac0fad72e00a',
)
SKLEARN13142 = _generic_pins(
    'sklearn13142', 'scikit-learn__scikit-learn-13142',
    'swebench/sweb.eval.x86_64.scikit-learn_1776_scikit-learn-13142@sha256:7c377ff6166931d3c231a0f8ee4db63a3e6581e85b9a5f0fd3be15125810c1f6',
)
XARRAY4094 = _generic_pins(
    'xarray4094', 'pydata__xarray-4094',
    'swebench/sweb.eval.x86_64.pydata_1776_xarray-4094@sha256:21f472d57540856fad92f411b7c0f14bc27bf9ecf349475ddb239feed865da73',
    memory_bytes=1073741824, memory_flag='1g',
)
SPHINX7975 = _generic_pins(
    'sphinx7975', 'sphinx-doc__sphinx-7975',
    'swebench/sweb.eval.x86_64.sphinx-doc_1776_sphinx-7975@sha256:d3f2fdaf40efeb5baedc99c9cfabe6635d6e7c3eef3a5135d565b60c9973226e',
)
SPHINX8435 = _generic_pins(
    'sphinx8435', 'sphinx-doc__sphinx-8435',
    'swebench/sweb.eval.x86_64.sphinx-doc_1776_sphinx-8435@sha256:54a12e369b601f5cd0957fb3bfbfb910bc0312b50a2e8a2868961f47bf050fdf',
)
PYLINT7228 = _generic_pins(
    'pylint7228', 'pylint-dev__pylint-7228',
    'swebench/sweb.eval.x86_64.pylint-dev_1776_pylint-7228@sha256:ed1a8584e2a1a211bea8bebe1a1b8e256f2394aa4388610bed5563a4da648971',
)
ASTROPY6938 = _generic_pins(
    'astropy6938', 'astropy__astropy-6938',
    'swebench/sweb.eval.x86_64.astropy_1776_astropy-6938@sha256:e71ac0096dd19e742e2e70d088e970ee10471347847409c89cd40dbf32f4715e',
)
ASTROPY14995 = _generic_pins(
    'astropy14995', 'astropy__astropy-14995',
    'swebench/sweb.eval.x86_64.astropy_1776_astropy-14995@sha256:6a204c3d4002b221144205ad13a0f414ea335170ae8327d3af2c5946b19b387d',
)
MATPLOTLIB23913 = _generic_pins(
    'matplotlib23913', 'matplotlib__matplotlib-23913',
    'swebench/sweb.eval.x86_64.matplotlib_1776_matplotlib-23913@sha256:99350b411fbc22efab01a089dd0201ed4fcb145b8db4c0d1cd159e40aea2d628',
    memory_bytes=1073741824, memory_flag='1g',
)
MATPLOTLIB25079 = _generic_pins(
    'matplotlib25079', 'matplotlib__matplotlib-25079',
    'swebench/sweb.eval.x86_64.matplotlib_1776_matplotlib-25079@sha256:3ebc1b5a373573d1fb817e23e1d32ecbb285f8e0c2646a865426943ff178a2c2',
    memory_bytes=1073741824, memory_flag='1g',
)
DJANGO13768 = _generic_pins(
    'django13768', 'django__django-13768',
    'swebench/sweb.eval.x86_64.django_1776_django-13768@sha256:2000bd17877656512b64f7a91fa1bd24321dbd48f6bf4d44b406a519b0a12b61',
    case_limit_seconds=360, lease_limit_seconds=1800,
)
DJANGO15252 = _generic_pins(
    'django15252', 'django__django-15252',
    'swebench/sweb.eval.x86_64.django_1776_django-15252@sha256:6fb27c04c61a568c3d4b6207ce9f9ad40fae0bc890c42e2ad82b64d744229e6f',
    case_limit_seconds=360, lease_limit_seconds=1800, memory_bytes=1073741824, memory_flag='1g',
)
SYMPY18835 = _generic_pins(
    'sympy18835', 'sympy__sympy-18835',
    'swebench/sweb.eval.x86_64.sympy_1776_sympy-18835@sha256:e00ce93032ab8436198e71ee714533ce7c4936960e33337acd2cac3ee2d1b46d',
)

CANONICAL_NOTLS_PROFILES = (
    FLASK4045,
    FLASK5063,
    PYTEST9359,
    SEABORN3010,
    SYMPY14308,
    XARRAY4493,
    SKLEARN13496,
    SKLEARN13142,
    XARRAY4094,
    SPHINX7975,
    SPHINX8435,
    PYLINT7228,
    ASTROPY6938,
    ASTROPY14995,
    MATPLOTLIB23913,
    MATPLOTLIB25079,
    DJANGO13768,
    DJANGO15252,
    SYMPY18835,
)
SEALABLE_NOTLS_PROFILES = tuple(profile for profile in CANONICAL_NOTLS_PROFILES if profile.terminal_sealable)


def canonical_pins(pins: object) -> _NoTlsPins:
    if not any(pins is profile for profile in CANONICAL_NOTLS_PROFILES):
        raise ValueError('canonical_nontls_profile_required')
    return pins
