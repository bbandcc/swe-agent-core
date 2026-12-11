"""Fixed candidate-only Xarray test entry. No gold patch or variant input."""
import json
import math
import os
from pathlib import Path
import resource
import sys

sys.path.insert(0,'/trusted')
from fixed_profile import FULL_TREE,MATERIAL_MANIFEST,TEST_PATCH,encoded,sha
from fixed_runtime import LIMIT,cleanup_children,inventory,materialize_worktree,progress,run,validate_materials,validate_status


def main():
    result={'phase':'entry','execution_admitted':False,'candidate_import_verified':False,
            'cleanup_children':False,'startup':{'isolated':bool(sys.flags.isolated),'no_site':bool(sys.flags.no_site)}}
    try:
        with progress('startup'):
            if (not sys.flags.isolated or not sys.flags.no_site or sys.version.split()[0]!='3.10.15'
                    or not validate_status(Path('/proc/self/status').read_text())):
                raise ValueError('guest_startup_profile')
            resource.setrlimit(resource.RLIMIT_FSIZE,(LIMIT,LIMIT));os.umask(0o077)
            root=Path('/trusted');materials=Path('/materials')
            support={'guest.py','fixed_profile.py','fixed_runtime.py','observer.py','cases.py'}
            if {p.name for p in root.iterdir()}!=support|{'candidate','test.patch','material_manifest.json','config.json','shim.py'}:
                raise ValueError('guest_input_layout')
            config=json.loads((root/'config.json').read_bytes())
            if (set(config)!={'entry_kind','execution_admitted','candidate_sha256','candidate_environment_sha256',
                              'material_manifest_sha256','support_sha256','host_code','environment_sha256','execution_deadline'}
                    or config['entry_kind']!='xarray4493-candidate-v2' or config['execution_admitted'] is not False
                    or config['material_manifest_sha256']!=MATERIAL_MANIFEST
                    or set(config['support_sha256'])!=support
                    or type(config['execution_deadline']) not in (int,float) or not math.isfinite(config['execution_deadline'])):
                raise ValueError('guest_fixed_configuration')
            identity={k:v for k,v in config.items() if k not in ('environment_sha256','candidate_sha256','execution_deadline')}
            if sha(encoded(identity))!=config['environment_sha256']:raise ValueError('guest_environment_identity')
            if any(sha((root/name).read_bytes())!=value for name,value in config['support_sha256'].items()):
                raise ValueError('guest_support_identity')
            if (sha((root/'test.patch').read_bytes())!=TEST_PATCH
                    or sha((root/'material_manifest.json').read_bytes())!=MATERIAL_MANIFEST):
                raise ValueError('guest_fixed_inputs')
        with progress('materials'):
            validate_materials(materials,MATERIAL_MANIFEST)
        with progress('source_inventory'):
            source,source_identity=inventory(materials/'source')
            if source_identity!=FULL_TREE:raise ValueError('guest_complete_source')
            files,candidate_sha=inventory(root/'candidate')
            if candidate_sha!=config['candidate_sha256'] or len(files)!=208 or not set(files)<=source.keys():
                raise ValueError('guest_candidate_identity')
        with progress('copy_overlay'):
            work=Path('/work/candidate')
            materialize_worktree(source,files,work,source_roots=(materials/'source',root/'candidate'))
        os.environ.update(HOME='/work',TMPDIR='/work/tmp',PYTHONHASHSEED='0',PYTHONIOENCODING='utf-8',
            PYTHONDONTWRITEBYTECODE='1',PYTEST_DISABLE_PLUGIN_AUTOLOAD='1',PIP_NO_INDEX='1',
            OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',NUMEXPR_NUM_THREADS='1',
            GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_GLOBAL='/dev/null',GIT_CONFIG_SYSTEM='/dev/null',GIT_CEILING_DIRECTORIES='/work')
        for key in ('PYTHONPATH','PYTHONHOME','PYTEST_ADDOPTS','PYTEST_PLUGINS'):os.environ.pop(key,None)
        os.environ['PYTEST_ADDOPTS']='-o cache_dir=/work/pytest-cache'
        Path('/work/tmp').mkdir()
        result.update(phase='prepare',candidate_sha256=candidate_sha,environment_sha256=config['environment_sha256'])
        with progress('git_patch'):
            for argv in (['git','apply','--check','/trusted/test.patch'],['git','apply','/trusted/test.patch']):
                if run(argv,'test-apply',15):raise ValueError('guest_fixed_test_patch_apply')
            before=inventory(work)[1]
        result['phase']='test'
        with progress('observer'):
            result['exit_code']=run([sys.executable,'-I','-S','-B','/trusted/observer.py'],'native',240)
        with progress('native_finish'):
            result['remaining_namespace_pids']=cleanup_children()
            result['cleanup_children']=not result['remaining_namespace_pids']
            for key,name in (('native_log','native.stdout'),('native_stderr','native.stderr')):
                result[key]=Path('/work',name).read_text(encoding='utf-8',errors='replace')
            observation_path=Path('/work/observation.json')
            if observation_path.stat().st_size>LIMIT:raise ValueError('guest_observation_limit')
            result['observation']=json.loads(observation_path.read_bytes())
            observation=result['observation']
            if observation['exit_code']!=result['exit_code'] or observation['bad_origins']:
                raise ValueError('guest_observer_incomplete')
            result['candidate_import_verified']=True
        with progress('post_audit'):
            result['source_unchanged']=inventory(work)[1]==before
            if not result['source_unchanged'] or not result['cleanup_children']:raise ValueError('guest_post_execution_state')
        result['phase']='completed'
    except Exception as error:
        result.update(error_type=type(error).__name__,error_message=str(error)[:200])
    finally:
        result['remaining_namespace_pids']=cleanup_children()
        result['cleanup_children']=not result['remaining_namespace_pids']
    print(json.dumps(result))


if __name__=='__main__':main()
