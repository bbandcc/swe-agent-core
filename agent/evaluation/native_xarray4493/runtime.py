"""Stdlib-only guest primitives; fixed material bytes are never installed."""
import hashlib
from contextlib import contextmanager
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import signal
import stat
import subprocess
import sys
import time

LIMIT = 4 * 1024 * 1024
VERSIONS = {'numpy':'1.23.0','pandas':'1.4.4','scipy':'1.11.1','pytest':'7.4.0',
            'dask':'2021.01.1','distributed':'2021.01.1','bokeh':'2.4.3','tornado':'6.1',
            'xarray':'0.16.3.dev100+ga5f53e203.d20260815'}
IMPORTS = ('numpy','pandas','scipy.linalg','tornado','bokeh','distributed','dask.array','xarray')
ABI_CHECKS = tuple('import:'+name for name in IMPORTS) + (
    'numpy-c-abi','pandas-numeric','scipy-linalg','dask-synchronous','xarray-dataset',
    'pandas-xarray-interop','fixed-compat-versions','fixed-image-foundations',
    'complete-import-origins','no-tornado-native-extension')


@contextmanager
def progress(stage):
    """Fixed stderr diagnostics only; never supplies execution/pass evidence."""
    allowed=('startup','materials','source_inventory','copy_overlay','git_patch',
             'observer','native_finish','post_audit')
    if type(stage) is not str or stage not in allowed:
        raise ValueError('fixed_xarray_progress_stage_required')
    def emit(phase):
        print(json.dumps({'kind':'xarray4493_progress_v1','stage':stage,'phase':phase,
                          'monotonic':time.monotonic()},separators=(',',':')),file=sys.stderr,flush=True)
    emit('start')
    try:yield
    finally:emit('end')


def validate_status(text):
    try:
        facts=dict(line.split(':',1) for line in text.splitlines() if ':' in line)
        return (all(facts[k].split()==['65534']*4 for k in ('Uid','Gid'))
                and facts['Groups'].split() in ([],['65534']) and facts['NoNewPrivs'].strip()=='1'
                and all(int(facts[k],16)==0 for k in ('CapInh','CapPrm','CapEff','CapBnd','CapAmb')))
    except (KeyError,ValueError,TypeError):
        return False


def digest(data):
    return hashlib.sha256(data).hexdigest()


def _inventory(root, *, max_bytes=160*1024*1024):
    files={};directories=[];total=0;count=0
    for parent,dirs,names in os.walk(root,followlinks=False):
        dirs.sort()
        for name in dirs+sorted(names):
            path=Path(parent)/name;info=path.lstat();count+=1
            if count>8192 or stat.S_ISLNK(info.st_mode):raise ValueError('guest_inventory_path')
            relative=path.relative_to(root).as_posix()
            if stat.S_ISDIR(info.st_mode):directories.append(relative);continue
            total+=info.st_size
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink!=1
                    or info.st_size>24*1024*1024 or total>max_bytes):
                raise ValueError('guest_inventory_limit')
            data=path.read_bytes()
            if len(data)!=info.st_size:raise ValueError('guest_inventory_changed')
            files[relative]=data
    manifest=[[name,digest(data),len(data)] for name,data in sorted(files.items())]
    manifest.extend((name,'directory') for name in sorted(directories))
    return files,digest(json.dumps(manifest,separators=(',',':'),ensure_ascii=False).encode()),set(directories)


def inventory(root, *, max_bytes=160*1024*1024):
    files,identity,_=_inventory(root,max_bytes=max_bytes)
    return files,identity


def materialize_worktree(source, candidate, destination, *, source_roots):
    """Write verified byte maps into a fresh private tree, never copying input modes.

    Caller owns the ordinary parent and excludes concurrent writers; partial output
    on failure is not a transaction. The host enforces its original case deadline.
    source_roots proves path separation only; callers verify their input bytes.
    """
    if type(source) is not dict or type(candidate) is not dict or not source:
        raise ValueError('guest_worktree_maps')
    merged=dict(source);overlay=dict(candidate)
    if not set(overlay)<=merged.keys():raise ValueError('guest_worktree_candidate_paths')
    directories=set();canonical=set();total=0
    for name,data in [*merged.items(),*overlay.items()]:
        if (type(name) is not str or not name or len(name)>1024 or '\\' in name or '\0' in name
                or PureWindowsPath(name).drive or PurePosixPath(name).is_absolute()
                or PurePosixPath(name).as_posix()!=name or '..' in PurePosixPath(name).parts
                or any(':' in p or p.endswith((' ','.')) or PureWindowsPath(p).is_reserved()
                    for p in PurePosixPath(name).parts)):
            raise ValueError('guest_worktree_path')
        if type(data) is not bytes or len(data)>24*1024*1024:
            raise ValueError('guest_worktree_bytes')
    merged.update(overlay)
    for name,data in merged.items():
        normalized=os.path.normcase(name)
        if normalized in canonical:raise ValueError('guest_worktree_alias')
        canonical.add(normalized);total+=len(data)
        directories.update(p.as_posix() for p in PurePosixPath(name).parents if p.as_posix()!='.')
    if (len(merged)+len(directories)>8192 or total>160*1024*1024
            or len({os.path.normcase(n) for n in directories})!=len(directories)
            or {os.path.normcase(n) for n in directories}&canonical):
        raise ValueError('guest_worktree_layout_or_limit')
    if type(source_roots) is not tuple or len(source_roots)!=2:
        raise ValueError('guest_worktree_source_roots')
    target=Path(destination);roots=tuple(Path(p) for p in source_roots)
    for path in (target,*roots):
        if (not path.is_absolute() or '..' in path.parts
                or any(p.is_symlink() or getattr(p,'is_junction',lambda:False)()
                    for p in (path,*path.parents))):raise ValueError('guest_worktree_ordinary_path')
    if (os.path.lexists(target) or not target.parent.is_dir()
            or any(not root.is_dir() for root in roots)):
        raise ValueError('guest_worktree_fresh_disjoint_root')
    paths=(target,*roots)
    if any(a.is_relative_to(b) or b.is_relative_to(a)
            for i,a in enumerate(paths) for b in paths[i+1:]):
        raise ValueError('guest_worktree_fresh_disjoint_root')
    target.mkdir(mode=0o700)
    target.chmod(0o700)
    for name in sorted(directories,key=lambda n:(len(PurePosixPath(n).parts),n)):
        (target/name).mkdir(mode=0o700)
        (target/name).chmod(0o700)
    for name,data in sorted(merged.items()):
        descriptor=os.open(target/name,os.O_WRONLY|os.O_CREAT|os.O_EXCL
            |getattr(os,'O_NOFOLLOW',0)|getattr(os,'O_BINARY',0),0o600)
        with os.fdopen(descriptor,'wb') as stream:
            if os.name=='posix':os.fchmod(stream.fileno(),0o600)
            if stream.write(data)!=len(data):raise OSError('guest_worktree_short_write')
    files,identity,actual_dirs=_inventory(target)
    if files!=merged or actual_dirs!=directories:raise ValueError('guest_worktree_post_audit')
    return files,identity


def validate_materials(root, expected_manifest):
    if {p.name for p in root.iterdir()}!={'source','deps','binary','manifest.json'}:
        raise ValueError('guest_material_layout')
    if digest((root/'manifest.json').read_bytes())!=expected_manifest:
        raise ValueError('guest_material_manifest')
    manifest=json.loads((root/'manifest.json').read_bytes())
    if set(manifest)!={'source','deps','binary'}:raise ValueError('guest_material_folders')
    for folder,count in (('source',266),('deps',2494),('binary',1510)):
        files,_,actual_dirs=_inventory(root/folder)
        if len(files)!=count or {n:digest(d) for n,d in files.items()}!=manifest[folder]:
            raise ValueError('guest_material_bytes')
        expected_dirs={p.as_posix() for n in files for p in Path(n).parents if p.as_posix()!='.'}
        if actual_dirs!=expected_dirs:raise ValueError('guest_material_directories')
    return manifest


def run(argv,name,timeout):
    with Path('/work/'+name+'.stdout').open('wb') as out,Path('/work/'+name+'.stderr').open('wb') as err:
        child=subprocess.Popen(argv,cwd='/work/candidate',stdin=subprocess.DEVNULL,
                               stdout=out,stderr=err,start_new_session=True,shell=False)
        try:return child.wait(timeout=timeout)
        finally:
            try:os.killpg(child.pid,signal.SIGKILL)
            except ProcessLookupError:pass
            child.wait(timeout=3)


def cleanup_children():
    """PID namespace contains only this guest and its children; bounded reap."""
    end=time.monotonic()+3
    while time.monotonic()<end:
        pids=[int(p.name) for p in Path('/proc').iterdir() if p.name.isdigit() and int(p.name)!=os.getpid()]
        if not pids:return []
        for pid in pids:
            try:os.kill(pid,signal.SIGKILL)
            except ProcessLookupError:pass
        while True:
            try:
                if os.waitpid(-1,os.WNOHANG)[0]==0:break
            except ChildProcessError:break
        time.sleep(.02)
    return [int(p.name) for p in Path('/proc').iterdir() if p.name.isdigit() and int(p.name)!=os.getpid()]
