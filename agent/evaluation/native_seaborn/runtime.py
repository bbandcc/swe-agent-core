"""Fixed stdlib runtime and audited Seaborn/numerical origins; no author inputs."""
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

INVOCATION="import hashlib,importlib.metadata,json,os,sys\nfrom pathlib import Path\nassert sys.flags.no_site==1 and sys.version_info[:3]==(3,9,20)\nassert not any(n=='seaborn' or n.startswith('seaborn.') for n in sys.modules)\nwork=Path('/tmp/work');site=Path(sys.prefix)/'lib/python3.9/site-packages'\nsys.path[:0]=[str(work)];sys.path.append(str(site));os.chdir(work)\nexpected=json.loads(Path('/trusted/config.json').read_text())['dependencies']\nassert {n:importlib.metadata.version(n) for n in expected}==expected\nimport numpy as np,pandas as pd,matplotlib as mpl,scipy,pytest,seaborn\nassert seaborn.__version__=='0.12.1.dev0' and mpl.get_backend().lower()=='agg'\nassert int(pd.Series(np.array([1,2],dtype='int64')).sum())==3\nsource={p.relative_to(work/'seaborn').as_posix():hashlib.sha256(p.read_bytes()).hexdigest()\n    for p in (work/'seaborn').rglob('*.py')}\ndef origins():\n    result={}\n    for name,module in list(sys.modules.items()):\n        if name=='seaborn' or name.startswith('seaborn.'):\n            path=Path(module.__file__).resolve();assert path.is_relative_to(work/'seaborn')\n            relative=path.relative_to(work/'seaborn').as_posix();digest=hashlib.sha256(path.read_bytes()).hexdigest()\n            assert source[relative]==digest;result[name]={'path':str(path),'sha256':digest}\n    assert Path(seaborn.__file__).resolve()==work/'seaborn/__init__.py'\n    return result\nbefore=origins();Path('/tmp/origin-before.json').write_text(json.dumps(before))\ncode=pytest.main(['--no-header','-rA','tests/_stats/test_regression.py'])\nafter=origins();Path('/tmp/origin-after.json').write_text(json.dumps(after))\nnumerical={}\nfor name,module in list(sys.modules.items()):\n    if any(name==n or name.startswith(n+'.') for n in ('numpy','pandas','matplotlib','scipy')):\n        location=getattr(module,'__file__',None)\n        if location:\n            path=Path(location).resolve();assert path.is_relative_to(site);numerical[name]=str(path)\nactual={n:importlib.metadata.version(n) for n in expected};assert actual==expected\nPath('/tmp/numerical.json').write_text(json.dumps({'numerical_origins':numerical,'image_dependencies':actual,\n    'numpy_abi':int(np.core.multiarray._get_ndarray_c_version()),'seaborn_version':seaborn.__version__,\n    'matplotlib_backend':mpl.get_backend().lower()}))\nsys.exit(code)\n"
