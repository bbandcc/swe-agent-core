"""Fixed stdlib runtime and audited pytest-origin invocation; no author inputs."""
import hashlib
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
LIMIT=4*1024*1024

def validate_status(text):
 facts=dict(line.split(':',1) for line in text.splitlines() if ':' in line)
 return (all(facts[k].split()==['65534']*4 for k in ('Uid','Gid'))
  and facts['Groups'].split() in ([],['65534']) and facts['NoNewPrivs'].strip()=='1'
  and all(int(facts[k],16)==0 for k in ('CapInh','CapPrm','CapEff','CapBnd','CapAmb')))

def source_digest(root):
    rows=[];total=0
    for parent,dirs,files in os.walk(root,followlinks=False):
        dirs[:]=sorted(d for d in dirs if d not in ('.git','.pytest_cache','__pycache__'))
        for name in dirs+sorted(files):
            path=Path(parent)/name;info=path.lstat();assert not path.is_symlink()
            if stat.S_ISDIR(info.st_mode):continue
            assert stat.S_ISREG(info.st_mode) and info.st_nlink==1
            total+=info.st_size;assert len(rows)<4096 and total<=64*1024*1024
            data=path.read_bytes();assert len(data)==info.st_size
            rows.append([path.relative_to(root).as_posix(),len(data),hashlib.sha256(data).hexdigest()])
    return hashlib.sha256(json.dumps(sorted(rows),separators=(',',':')).encode()).hexdigest()

def run(argv,name,timeout):
    with Path('/tmp/'+name+'.stdout').open('wb') as out,Path('/tmp/'+name+'.stderr').open('wb') as err:
        child=subprocess.Popen(argv,cwd='/tmp/work',stdin=subprocess.DEVNULL,stdout=out,stderr=err,
            start_new_session=True,shell=False)
        try:return child.wait(timeout=timeout)
        finally:
            try:os.killpg(child.pid,signal.SIGKILL)
            except ProcessLookupError:pass
            child.wait(timeout=3)

INVOCATION=r'''
import hashlib,importlib.metadata,json,os,sys
from pathlib import Path
root=Path('/tmp/work/src');site=Path(sys.prefix)/'lib/python3.9/site-packages'
assert sys.flags.no_site==1 and not any(n=='pytest' or n=='_pytest' or n.startswith('_pytest.') for n in sys.modules)
sys.path[:0]=[str(root)];sys.path.append(str(site));os.chdir('/tmp/work')
expected={'attrs':'23.1.0','iniconfig':'2.0.0','packaging':'23.1','pluggy':'0.13.1','py':'1.11.0','tomli':'2.0.2'}
assert {n:importlib.metadata.version(n) for n in expected}==expected
source={p.relative_to(root).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob('*.py')}
import pytest,_pytest
def origins():
 result={}
 for name,module in list(sys.modules.items()):
  if name=='pytest' or name.startswith('pytest.') or name=='_pytest' or name.startswith('_pytest.'):
   kind='file'
   if name=='pytest.collect' and '__file__' not in vars(module):
    cls=type(module);assert cls.__name__=='FakeCollectModule' and cls.__module__=='pytest.collect'
    assert vars(module).get('_FakeCollectModule__pytest') is pytest
    paths={Path(getattr(cls,method).__code__.co_filename).resolve() for method in ('__init__','__getattr__','__dir__')}
    assert paths=={root/'pytest/collect.py'}
    path=paths.pop();kind='compat-proxy-defined-in-source'
   else:path=Path(module.__file__).resolve()
   assert path.is_relative_to(root)
   relative=path.relative_to(root).as_posix();digest=hashlib.sha256(path.read_bytes()).hexdigest()
   assert source[relative]==digest
   result[name]={'path':str(path),'sha256':digest,'origin_kind':kind}
 assert Path(pytest.__file__).resolve()==root/'pytest/__init__.py'
 assert Path(_pytest.__file__).resolve()==root/'_pytest/__init__.py'
 return result
before=origins();Path('/tmp/origin-before.json').write_text(json.dumps(before))
code=pytest.main(['-rA','testing/code/test_source.py'])
after=origins();Path('/tmp/origin-after.json').write_text(json.dumps(after))
sys.exit(code)
'''
