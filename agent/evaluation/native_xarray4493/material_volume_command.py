"""Bounded Xarray transport CLI; reviewed probe implementation, no research import."""
from dataclasses import dataclass
from pathlib import Path
from contextlib import ExitStack
import json
import math
import os
import re
import stat
import subprocess
import time


@dataclass(frozen=True,slots=True)
class CommandResult:
    returncode: int | None
    stdout: bytes
    stderr: bytes
    error_code: str | None


def docker_call(argv: list[str], *, directory: Path, label: str, deadline: float,
                timeout: float=10, stdin_path: Path | None=None) -> CommandResult:
    started=time.monotonic()
    if type(deadline) not in (int,float) or not math.isfinite(deadline) or deadline<=started:
        return CommandResult(None,b'',b'','DEADLINE')
    if (type(argv) is not list or not 1<=len(argv)<=64
            or any(type(arg) is not str or not arg or '\0' in arg or len(arg)>2048 for arg in argv)
            or argv[0] not in ('version','image','volume','container','create','start','cp','inspect','rm')
            or type(label) is not str or re.fullmatch('[0-9]{2}-[a-z0-9-]{1,48}',label) is None
            or type(timeout) not in (int,float) or not math.isfinite(timeout) or not 0<timeout<=120):
        return CommandResult(None,b'',b'','CONFIGURATION')
    directory=Path(directory).absolute()
    if (not directory.is_dir() or any(p.is_symlink() or p.is_junction() for p in (directory,*directory.parents))):
        return CommandResult(None,b'',b'','OUTPUT_PATH')
    out_path=directory/(label+'.stdout');err_path=directory/(label+'.stderr')
    if any(p.exists() for p in (out_path,err_path,directory/(label+'.json'))):
        return CommandResult(None,b'',b'','CAPTURE_EXISTS')
    process=None;code=None;error=None;expires=min(deadline,started+timeout)
    try:
        with ExitStack() as resources:
            stdin=subprocess.DEVNULL
            if stdin_path is not None:
                stdin_path=Path(stdin_path).absolute()
                if any(p.is_symlink() or p.is_junction() for p in (stdin_path,*stdin_path.parents)):
                    raise ValueError('linked_stdin')
                descriptor=os.open(stdin_path,os.O_RDONLY|getattr(os,'O_BINARY',0)|getattr(os,'O_NONBLOCK',0)|getattr(os,'O_NOFOLLOW',0))
                try:
                    info=os.fstat(descriptor)
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:raise ValueError('ordinary_stdin_required')
                    stdin=os.fdopen(descriptor,'rb')
                except BaseException:
                    os.close(descriptor);raise
                resources.enter_context(stdin)
            out=resources.enter_context(out_path.open('xb'));err=resources.enter_context(err_path.open('xb'))
            try:
                if time.monotonic()>=expires:raise TimeoutError('before_dispatch')
                process=subprocess.Popen(['docker',*argv],stdin=stdin,stdout=out,stderr=err,shell=False)
                while process.poll() is None:
                    if out_path.stat().st_size>4*1024*1024 or err_path.stat().st_size>65536:
                        raise ValueError('output_limit')
                    if time.monotonic()>=expires:raise TimeoutError('command_deadline')
                    time.sleep(.02)
                code=process.returncode
            finally:
                if process is not None and process.poll() is None:
                    process.kill();process.wait(timeout=2)
    except Exception as exception:
        error='COMMAND_'+type(exception).__name__
    def preview(path,limit):
        if not path.is_file():return b''
        with path.open('rb') as stream:return stream.read(limit)
    stdout=preview(out_path,4*1024*1024);stderr=preview(err_path,65536)
    if (out_path.is_file() and out_path.stat().st_size>4*1024*1024
            or err_path.is_file() and err_path.stat().st_size>65536):error='OUTPUT_LIMIT'
    record={'argv':['docker',*argv],'returncode':code,'error_code':error,'deadline':deadline,
        'timeout_seconds':timeout,'elapsed_seconds':time.monotonic()-started,
        'stdin_file':str(stdin_path) if stdin_path is not None else None,
        'stdout_bytes':out_path.stat().st_size if out_path.is_file() else 0,
        'stderr_bytes':err_path.stat().st_size if err_path.is_file() else 0}
    try:
        with (directory/(label+'.json')).open('x',encoding='utf-8') as stream:json.dump(record,stream,indent=2)
    except OSError:error='COMMAND_RECORD_ERROR'
    return CommandResult(code,stdout,stderr,error)
