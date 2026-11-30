"""Portable fixed data and byte manifests; safe to import on host and in guest."""
import hashlib
import json
import math
import os
from pathlib import Path
import stat
import time

TASK='pytest-dev__pytest-9359'
BASE='e2ee3144ed6e241dea8d96215fcdca18b3892551'
IMAGE='swebench/sweb.eval.x86_64.pytest-dev_1776_pytest-9359@sha256:05b6b341a6dd4a1ac65c2e2e2bf01f908cd0f6e1865c4a57e3f473be5bf5ba5c'
SOURCE='a40f7d6a765580dfaf8655cf0d13056fd1fb3d42a3ea3d89d48035fa1687ab24'
BASELINE='10acf6c91cc15da0a6a5f350143c28dfddea76d8b95dd761e529a0257d6c6204'
SPEC='4aff64b6427f3b76fea70c710982ea8f70700c41e90739b0457532aedc5b840a'
TEST_PATCH='44dafb9d328533b6fdd3cc6a57c2e3ed0cd4f1fb5ec23f116aac47508eac4662'
ARGV=['pytest','-rA','testing/code/test_source.py']
POLICY={'editable_prefixes':['.'],'protected_paths':['.git','testing','tests',
    '.pytest_cache','__pycache__','.mypy_cache','.ruff_cache','src/pytest.egg-info'],'max_entries':4096,
    'max_total_bytes':67108864,'max_changed_bytes':262144,
    'immutable_paths':['src/_pytest/_version.py','pyproject.toml','setup.cfg','tox.ini','pytest.ini','conftest.py']}
PINS={'attrs':'23.1.0','iniconfig':'2.0.0','packaging':'23.1','pluggy':'0.13.1','py':'1.11.0','tomli':'2.0.2'}
VERSION_SHA='2a86d41a83ff15ec86e1ada4057a271406dbbf04b35febdea4042073c02ee232'


def check_deadline(execution_deadline):
    """Check the caller's original absolute end; never create or renew one."""
    if type(execution_deadline) not in (int,float) or not math.isfinite(execution_deadline):
        raise ValueError('finite_pytest_data_deadline_required')
    if time.monotonic()>=execution_deadline:raise ValueError('pytest_data_deadline')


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
