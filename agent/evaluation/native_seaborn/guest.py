"""Fixed candidate-only Seaborn guest; evaluator gold and variants are absent."""
import json
import os
from pathlib import Path
import resource
import shutil
import sys

sys.path.insert(0,'/trusted')
from fixed_profile import ARGV,BASE,BASELINE,IMAGE,PINS,POLICY,SOURCE,SPEC,TEST_PATCH,VERSION_SHA,hidden,sha,tree
from fixed_runtime import INVOCATION,LIMIT,run,source_digest,validate_status


def main():
    result={'phase':'entry','entry_kind':'seaborn-candidate-v1','candidate_import_verified':False,
        'execution_admitted':False,'cleanup_children':False}
    try:
        if not validate_status(Path('/proc/self/status').read_text()):raise ValueError('entry_profile')
        resource.setrlimit(resource.RLIMIT_FSIZE,(LIMIT,LIMIT));os.umask(0o077)
        root=Path('/trusted')
        if {p.name for p in root.iterdir()}!={'guest.py','fixed_profile.py','fixed_runtime.py','shim.py','config.json','candidate','test.patch'}:
            raise ValueError('unexpected_candidate_input')
        config=json.loads((root/'config.json').read_text())
        required={'execution_admitted','entry_kind','base_commit','image','source_sha256','baseline_sha256','task_spec_sha256',
            'policy','candidate_sha256','test_patch_sha256','dependencies','argv','environment_sha256','support_sha256'}
        if (set(config)!=required or config['execution_admitted'] is not False or config['entry_kind']!='seaborn-candidate-v1' or config['base_commit']!=BASE
                or config['image']!=IMAGE or config['source_sha256']!=SOURCE or config['baseline_sha256']!=BASELINE
                or config['task_spec_sha256']!=SPEC or config['policy']!=POLICY or config['test_patch_sha256']!=TEST_PATCH
                or config['dependencies']!=PINS or config['argv']!=ARGV):raise ValueError('fixed_candidate_configuration')
        if set(config['support_sha256'])!={'guest.py','fixed_profile.py','fixed_runtime.py'}:raise ValueError('support_layout')
        if any(sha((root/name).read_bytes())!=digest for name,digest in config['support_sha256'].items()):raise ValueError('support_identity')
        if sha((root/'test.patch').read_bytes())!=TEST_PATCH:raise ValueError('test_patch_identity')
        if tree(Path('/testbed'))[3]!=SOURCE or tree(Path('/testbed'),model=True)[2]!=BASELINE:raise ValueError('image_source_identity')
        for path in (root/'candidate').rglob('*'):
            if hidden(path.relative_to(root/'candidate').as_posix()):raise ValueError('private_candidate_path')
        files,_,candidate_sha,_=tree(root/'candidate')
        if candidate_sha!=config['candidate_sha256']:raise ValueError('candidate_identity')
        if sha((root/'candidate/seaborn/__init__.py').read_bytes())!=VERSION_SHA:raise ValueError('immutable_version_identity')
        work=Path('/tmp/work');shutil.copytree('/testbed',work,ignore=shutil.ignore_patterns('.git'))
        shutil.copytree(root/'candidate',work,dirs_exist_ok=True)
        if tree(work,model=True)[0]!=files:raise ValueError('candidate_overlay_identity')
        os.environ.update(HOME='/tmp',MPLCONFIGDIR='/tmp/matplotlib',MPLBACKEND='Agg',
            OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',NUMEXPR_NUM_THREADS='1',PYTHONDONTWRITEBYTECODE='1',PYTHONHASHSEED='0',PYTHONIOENCODING='utf-8',
            PYTEST_DISABLE_PLUGIN_AUTOLOAD='1',PIP_NO_INDEX='1',GIT_CONFIG_NOSYSTEM='1',
            GIT_CONFIG_GLOBAL='/dev/null',GIT_CONFIG_SYSTEM='/dev/null')
        for key in ('PYTHONPATH','PYTHONHOME','PYTEST_ADDOPTS','PYTEST_PLUGINS'):os.environ.pop(key,None)
        os.environ['PYTEST_ADDOPTS']='-o cache_dir=/tmp/pytest-cache'
        result.update(phase='prepare',candidate_sha256=candidate_sha,environment_sha256=config['environment_sha256'])
        if run(['git','apply','/trusted/test.patch'],'test-apply',10):raise ValueError('fixed_test_patch_apply')
        before=source_digest(work);result['runtime_source_sha256']=before
        result['phase']='test';result['exit_code']=run([sys.executable,'-I','-S','-B','-c',INVOCATION],'native',120)
        result['native_log']=Path('/tmp/native.stdout').read_text(errors='replace')
        result['native_stderr']=Path('/tmp/native.stderr').read_text(errors='replace')
        result['origin_before']=json.loads(Path('/tmp/origin-before.json').read_text())
        result['origin_after']=json.loads(Path('/tmp/origin-after.json').read_text())
        result.update(json.loads(Path('/tmp/numerical.json').read_text()))
        result['candidate_import_verified']=True;result['source_unchanged']=source_digest(work)==before
        result['remaining_namespace_pids']=[int(p.name) for p in Path('/proc').iterdir() if p.name.isdigit() and int(p.name)!=os.getpid()]
        if not result['source_unchanged'] or result['remaining_namespace_pids']:raise ValueError('post_execution_state')
        result.update(phase='completed',cleanup_children=True)
    except Exception as error:
        result.update(error_type=type(error).__name__,error_message=str(error)[:200])
        for key,name in (('native_log','native.stdout'),('native_stderr','native.stderr')):
            path=Path('/tmp')/name
            if path.is_file() and path.stat().st_size<=LIMIT:result[key]=path.read_text(errors='replace')
    print(json.dumps(result))


if __name__=='__main__':main()
