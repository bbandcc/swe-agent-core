"""Portable fixed data and byte manifests; safe to import on host and in guest."""
import hashlib
import json
import math
import os
from pathlib import Path
import stat
import time

TASK='mwaskom__seaborn-3010'
BASE='0f5a013e2cf43562deec3b879458e59a73853813'
IMAGE='swebench/sweb.eval.x86_64.mwaskom_1776_seaborn-3010@sha256:9f0f58e6cdffc87de2276e55d2f878155d52bfe403d7621d52f3d39c12b3deda'
SOURCE='039b16a85919407ee885fbc9073d5d7cf7c77a16e8ec6e56d0dd4bc0d4ffff1b'
BASELINE='c7dd010f001ec1e7a0c6a087aea0a2c4c80b9fd1714e3e838e40416cfab758ac'
SPEC='a4f89985db1d0b0d347c3d5658cd1615fdf6351cd7b27bc6b9b72a60f84ab5d2'
TEST_PATCH='1ba4f740fddbe1d3e1b82f09cf4dc724bd0d65eeed3a108f0892519b0ec8761b'
ARGV=['pytest','--no-header','-rA','tests/_stats/test_regression.py']
POLICY={'editable_prefixes':['.'],'protected_paths':['.git','testing','tests',
    '.pytest_cache','__pycache__','.mypy_cache','.ruff_cache','seaborn.egg-info'],'max_entries':4096,
    'max_total_bytes':67108864,'max_changed_bytes':262144,
    'immutable_paths':['seaborn/__init__.py','pyproject.toml','setup.cfg','setup.py','tox.ini','pytest.ini','conftest.py']}
PINS={'contourpy': '1.1.0', 'coverage': '7.6.4', 'cycler': '0.11.0', 'exceptiongroup': '1.2.2', 'execnet': '2.1.1', 'flake8': '7.1.1', 'fonttools': '4.42.1', 'importlib-resources': '6.0.1', 'iniconfig': '2.0.0', 'kiwisolver': '1.4.5', 'matplotlib': '3.7.2', 'mccabe': '0.7.0', 'mypy': '1.13.0', 'mypy-extensions': '1.0.0', 'numpy': '1.25.2', 'packaging': '23.1', 'pandas': '2.0.0', 'pillow': '10.0.0', 'pip': '24.2', 'pluggy': '1.5.0', 'pycodestyle': '2.12.1', 'pyflakes': '3.2.0', 'pyparsing': '3.0.9', 'pytest': '8.3.3', 'pytest-cov': '5.0.0', 'pytest-xdist': '3.6.1', 'python-dateutil': '2.8.2', 'pytz': '2023.3.post1', 'scipy': '1.11.2', 'setuptools': '75.1.0', 'six': '1.16.0', 'tomli': '2.0.2', 'typing-extensions': '4.12.2', 'tzdata': '2023.1', 'wheel': '0.44.0', 'zipp': '3.16.2'}
VERSION_SHA='33cdae41bcb2e2d2c703b733f2018849724e0e12d84e17b205ccadb8471cc80e'


def check_deadline(execution_deadline):
    """Check the caller's original absolute end; never create or renew one."""
    if type(execution_deadline) not in (int,float) or not math.isfinite(execution_deadline):
        raise ValueError('finite_seaborn_data_deadline_required')
    if time.monotonic()>=execution_deadline:raise ValueError('seaborn_data_deadline')


def sha(data):return hashlib.sha256(data).hexdigest()


def encoded(data):return json.dumps(data,sort_keys=True,separators=(',',':')).encode()


def hidden(name):
    parts=name.casefold().split('/');base=parts[-1]
    return (any(p in ('testing','tests','.git','__pycache__','.pytest_cache','.mypy_cache','.ruff_cache','.ssh','.aws','credentials')
        or p.endswith('.egg-info') for p in parts) or base in ('credentials.json','id_rsa','id_ed25519','.env')
        or base.startswith('.env.') or base.endswith(('.pyc','.pyo')))


def tree(root,*,model=False):
    """Bounded regular files, directories, portable snapshot and image-file digests."""
    root=Path(root);files={};directories=[];total=0;count=0;seen=set()
    for parent,dirs,names in os.walk(root,followlinks=False):
        dirs[:]=sorted(d for d in dirs if d!='.git' and not (model and hidden((Path(parent)/d).relative_to(root).as_posix())))
        for name in dirs+sorted(names):
            path=Path(parent)/name;relative=path.relative_to(root).as_posix()
            if model and hidden(relative):continue
            count+=1
            if count>4096 or relative.casefold() in seen:raise ValueError('tree_entry_limit_or_alias')
            seen.add(relative.casefold());info=path.lstat()
            if stat.S_ISDIR(info.st_mode):directories.append(relative);continue
            if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:raise ValueError('tree_nonregular')
            total+=info.st_size
            if total>64*1024*1024:raise ValueError('tree_byte_limit')
            data=path.read_bytes()
            if len(data)!=info.st_size:raise ValueError('tree_changed')
            files[relative]=data
    if model:
        # Image export materializes file parents and deliberately omits empty image directories.
        directories=sorted({str(p) for n in files for p in Path(n).parents if str(p)!='.'})
        directories=[p.replace('\\','/') for p in directories]
    rows=[[name,sha(data),len(data)] for name,data in sorted(files.items())]
    manifest=json.dumps(rows+[(d,'directory') for d in sorted(directories)],separators=(',',':'),ensure_ascii=False).encode()
    image_rows=[[name,len(data),sha(data)] for name,data in sorted(files.items())]
    source=sha(json.dumps(image_rows,separators=(',',':')).encode())
    return files,tuple(sorted(directories)),sha(manifest),source
