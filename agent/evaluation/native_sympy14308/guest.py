"""Run the fixed legacy SymPy observer inside its owned Linux container."""
import json
import os
from pathlib import Path
import resource
import signal
import stat
import sys


TRUSTED = Path('/trusted')
sys.path.insert(0, str(TRUSTED))
from fixed_runtime import ARGV, ARCHIVE_HASH, LIMIT, PATCH_HASH, WHEEL_HASH, WHEEL_NAME, WORK, apply_edits, digest, run, unpack, validate_status


INVOKE = '''
import hashlib,json,os,runpy,sys
from pathlib import Path
sys.path[:0]=['/tmp/work/bin','/tmp/work','/tmp/site']
os.chdir('/tmp/work')
import sympy,mpmath
origin=Path(sympy.__file__).resolve()
if origin!=Path('/tmp/work/sympy/__init__.py') or list(sympy.__path__)!=['/tmp/work/sympy']:
    raise ValueError('SymPy origin changed')
if mpmath.__version__!='1.3.0' or not str(Path(mpmath.__file__).resolve()).startswith('/tmp/site/mpmath/'):
    raise ValueError('mpmath origin changed')
Path('/tmp/origin.json').write_text(json.dumps({'path':str(origin),'sha256':hashlib.sha256(origin.read_bytes()).hexdigest()}))
sys.argv=json.loads(sys.argv[1])
runpy.run_path('/tmp/work/bin/test',run_name='__main__')
'''


def tree_fingerprint():
    files, total = [], 0
    for path in WORK.rglob('*'):
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode):
            continue
        total += info.st_size
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or total > 64*1024**2 or len(files) >= 4096:
            raise ValueError('SymPy work tree changed type or exceeded its limit')
        body = path.read_bytes()
        if len(body) != info.st_size:
            raise ValueError('SymPy work tree changed while reading')
        files.append((str(path.relative_to(WORK)), digest(body)))
    return digest(json.dumps(sorted(files), separators=(',', ':')).encode())


def execute():
    signal.alarm(120)
    if (sys.argv[1:] or sys.version.split()[0] != '3.6.13'
            or not validate_status(Path('/proc/self/status').read_text())
            or {path.name for path in TRUSTED.iterdir()} != {
                'guest.py','fixed_runtime.py','shim.py','config.json','candidate.json','source.tar','test.patch',WHEEL_NAME}):
        raise ValueError('SymPy guest entry changed')
    config = json.loads((TRUSTED/'config.json').read_bytes())
    delta = (TRUSTED/'candidate.json').read_bytes()
    for name, expected in (('source.tar', ARCHIVE_HASH), (WHEEL_NAME, WHEEL_HASH), ('test.patch', PATCH_HASH)):
        if digest((TRUSTED/name).read_bytes()) != expected:
            raise ValueError('Fixed SymPy guest material changed')
    if tuple(config['argv']) != ARGV or digest(delta) != config['delta_sha256']:
        raise ValueError('SymPy evaluation command or edits changed')
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_FSIZE, (LIMIT, LIMIT))
    unpack(TRUSTED/'source.tar')
    edits = apply_edits(json.loads(delta))
    os.environ.update(PYTHONHASHSEED='0', PYTHONIOENCODING='utf-8', GIT_CONFIG_NOSYSTEM='1',
                      GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_SYSTEM='/dev/null', GIT_TERMINAL_PROMPT='0')
    if run([sys.executable,'-m','pip','--isolated','install','--no-index','--no-deps','--target','/tmp/site',
            str(TRUSTED/WHEEL_NAME)], 'deps', 25) or run(['git','apply','/trusted/test.patch'], 'patch', 12):
        raise ValueError('SymPy offline materials could not be applied')
    before = tree_fingerprint()
    exit_code = run([sys.executable,'-I','-B','-c',INVOKE,json.dumps(ARGV)], 'native', 65)
    origin = json.loads(Path('/tmp/origin.json').read_bytes())
    children = [path.name for path in Path('/proc').iterdir() if path.name.isdigit() and int(path.name)!=os.getpid()]
    return {'phase':'completed','candidate_sha256':config['candidate_sha256'],
            'environment_sha256':config['environment_sha256'],'exit_code':exit_code,'edits':edits,'origin':origin,
            'candidate_import_verified':origin['sha256']==config['origin_sha256'],
            'cleanup_children':not children,'source_unchanged':before==tree_fingerprint(),
            'native_log':Path('/tmp/native.stdout').read_text(encoding='utf-8'),
            'native_stderr':Path('/tmp/native.stderr').read_text(encoding='utf-8')}


if __name__ == '__main__':
    try:
        result = execute()
    except Exception as error:
        result = {'phase':'error','error_type':type(error).__name__,'error_message':str(error)[:160]}
    print(json.dumps(result))
