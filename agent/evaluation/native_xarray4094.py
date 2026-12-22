"""Closed pandas 1.4.4 projection from xarray4094-compat/AUTHOR_CALIBRATION_20261129.json."""
from pathlib import Path
import stat

from agent.evaluation.native_nontls_profile import XARRAY4094
from agent.evaluation.repository_observer import tree_fingerprint

TARGET = '/trusted-pandas'
TREE_SHA256 = 'b727bc7d1d876a17da443c46c682f288c30110a84c39a12231c84c471bdd0d6d'


def pandas_bind(pins, root: Path) -> str:
    """Build one Docker CSV argument. No profile, destination or option overrides."""
    if pins is not XARRAY4094:
        raise ValueError('xarray4094_pandas_only')
    if (not isinstance(root, Path) or not root.is_absolute()
            or '..' in root.parts or any(c in str(root) for c in ',"\r\n')):
        raise ValueError('invalid_pandas_root')
    for part in (*reversed(root.parents), root):
        info = part.lstat()
        if (not stat.S_ISDIR(info.st_mode) or part.is_junction()
                or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError('linked_pandas_root')
    if root.resolve(strict=True) != root:
        raise ValueError('noncanonical_pandas_root')
    return f'type=bind,source={root},target={TARGET},readonly,bind-propagation=rprivate'


def verify_projection(pins, root: Path) -> str:
    mount = pandas_bind(pins, root)
    if tree_fingerprint(root) != TREE_SHA256:
        raise ValueError('pandas144_projection_changed')
    return mount


def verify_mountinfo(data: bytes) -> None:
    """Inspect per-mount flags, not the underlying filesystem's superblock flags."""
    target = TARGET.encode()
    found = False
    for line in data.splitlines():
        fields = line.split()
        if len(fields) < 10 or fields[4].startswith(target + b'/'):
            raise ValueError('invalid_pandas_mountinfo')
        if fields[4] != target:
            continue
        options = set(fields[5].split(b','))
        # A private bind has no shared/master propagation fields before "-".
        if (found or fields[6] != b'-' or b'ro' not in options
                or options.intersection((b'rw', b'noexec'))):
            raise ValueError('unsafe_pandas_mount')
        found = True
    if not found:
        raise ValueError('missing_pandas_mount')
