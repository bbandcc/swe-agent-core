"""Frozen candidate data admission; execution remains explicitly unavailable."""
from dataclasses import asdict, dataclass
from pathlib import Path
from agent.evaluation.repository_candidate import CandidatePolicy, RepositoryCandidateSnapshot, freeze_candidate
from agent.evaluation.native_task_spec import NativeTaskSpec
from agent.workspace import has_single_regular_file_link
from .profile import BASE, IMAGE, SOURCE, BASELINE, SPEC, TEST_PATCH, MATERIAL_MANIFEST, sha, encoded, check_deadline
from .export import capture, publish_files, ordinary_path
from .view import hidden


def fixed_policy() -> CandidatePolicy:
    """C1 edits existing Xarray Python implementation only."""
    return CandidatePolicy(editable_prefixes=('xarray',), max_changed_bytes=2*1024*1024,
        protected_paths=('tests','testing','properties','xarray/tests','.git'),
        immutable_paths=('xarray/__init__.py','xarray/backends/__init__.py',
                         'xarray/coding/__init__.py','xarray/core/__init__.py',
                         'xarray/plot/__init__.py','xarray/util/__init__.py',
                         'xarray/py.typed','xarray/static'))


@dataclass(frozen=True, slots=True)
class PreparedXarray4493Candidate:
    directory: Path
    baseline_root: Path
    task: NativeTaskSpec
    policy: CandidatePolicy
    candidate_sha256: str
    environment_sha256: str
    inputs_sha256: str
    host_code_sha256: str

    @property
    def inputs(self) -> Path:
        return self.directory/'inputs'

    @property
    def execution_admitted(self) -> bool:
        return False


def host_identity(*, execution_deadline) -> dict[str,str]:
    check_deadline(execution_deadline)
    package=Path(__file__).resolve().parent; agent_root=package.parents[1]
    paths=[package/n for n in ('__init__.py','profile.py','export.py','view.py','candidate.py')]
    paths += [package.parent/n for n in ('__init__.py','native_source_view.py',
        'repository_candidate.py','repository_observer.py','native_task_spec.py','benchmark_manifest.py')]
    paths += [agent_root/'__init__.py']+[agent_root/'workspace'/n for n in ('__init__.py','paths.py','policy.py')]
    result={}
    for path in sorted(paths):
        check_deadline(execution_deadline)
        if not has_single_regular_file_link(path):
            raise ValueError('unsafe_xarray4493_implementation')
        result[path.relative_to(agent_root).as_posix()]=sha(path.read_bytes())
        check_deadline(execution_deadline)
    return result


def _fixed_inputs(policy,task,test_patch,material_manifest):
    if type(policy) is not CandidatePolicy or policy!=fixed_policy():
        raise ValueError('fixed_complete_policy_required')
    if type(task) is not NativeTaskSpec or sha(encoded(asdict(task)))!=SPEC:
        raise ValueError('fixed_task_spec_required')
    if type(test_patch) is not bytes or sha(test_patch)!=TEST_PATCH:
        raise ValueError('fixed_test_patch_identity')
    if type(material_manifest) is not bytes or sha(material_manifest)!=MATERIAL_MANIFEST:
        raise ValueError('fixed_material_manifest_identity')


def _candidate_files(baseline_root,root,end):
    base,manifest=capture(baseline_root,execution_deadline=end)
    if sha(manifest)!=BASELINE:
        raise ValueError('complete_model_baseline_identity')
    files,manifest=capture(root,execution_deadline=end)
    if set(files)!=set(base):
        raise ValueError('existing_source_inventory_required')
    changed_bytes=0
    for name,data in files.items():
        check_deadline(end)
        if data!=base[name]:
            changed_bytes+=len(base[name])+len(data)
            if changed_bytes>fixed_policy().max_changed_bytes:
                raise ValueError('changed_byte_limit')
        if hidden(name):
            raise ValueError('protected_candidate_path')
        if data!=base[name] and (not name.startswith('xarray/') or not name.endswith('.py')
                or Path(name).name.casefold() in ('__init__.py','_version.py','version.py','conftest.py')):
            raise ValueError('immutable_configuration_or_entrypoint')
    return files,manifest


def _config(candidate_sha,host_code):
    identity={'base_commit':BASE,'image':IMAGE,'source_sha256':SOURCE,'baseline_sha256':BASELINE,
        'task_spec_sha256':SPEC,'test_patch_sha256':TEST_PATCH,'material_manifest_sha256':MATERIAL_MANIFEST,
        'policy':asdict(fixed_policy()),'host_code':host_code}
    return {**identity,'entry_kind':'xarray4493-candidate-data-v1','execution_admitted':False,
        'material_projection_execution_admitted':False,'candidate_sha256':candidate_sha,
        'environment_sha256':sha(encoded(identity))}


def prepare_candidate(snapshot,policy,*,baseline_root,task,test_patch,material_manifest,directory,execution_deadline):
    """Use the original absolute end throughout preparation; never renew it.

    Material manifest binds the reviewed binary/entrypoint DATA identity only.
    C1 does not copy, install, execute or validate the projection payload itself.
    Failed staging is retained for diagnosis and is never execution admission.
    """
    end=execution_deadline;check_deadline(end)
    if type(snapshot) is not RepositoryCandidateSnapshot:
        raise ValueError('public_frozen_snapshot_required')
    _fixed_inputs(policy,task,test_patch,material_manifest)
    baseline_root=ordinary_path(baseline_root,existing=True,execution_deadline=end)
    snapshot_root=ordinary_path(snapshot.root,existing=True,execution_deadline=end)
    files,manifest=_candidate_files(baseline_root,snapshot_root,end)
    if sha(manifest)!=snapshot.tree_sha256 or manifest!=snapshot.manifest_bytes or sha(snapshot.patch)!=snapshot.patch_sha256:
        raise ValueError('candidate_snapshot_changed')
    directory=ordinary_path(directory,existing=False,execution_deadline=end)
    if (directory.exists() or any(p.is_symlink() or p.is_junction() for p in (directory,*directory.parents))
            or any(a==directory or a in directory.parents or directory in a.parents for a in (baseline_root,snapshot_root))):
        raise ValueError('fresh_disjoint_preparation_required')
    check_deadline(end);directory.mkdir();check_deadline(end)
    sealed=freeze_candidate(baseline_root,snapshot_root,policy,directory/'sealed')
    check_deadline(end)
    if not sealed.ok:
        raise ValueError('candidate_public_seal:'+str(sealed.error_code))
    if any(getattr(sealed.snapshot,n)!=getattr(snapshot,n) for n in ('manifest_bytes','entries','changes','patch')):
        raise ValueError('candidate_public_seal_identity')
    host_code=host_identity(execution_deadline=end);config=_config(snapshot.tree_sha256,host_code)
    inputs=directory/'inputs';inputs.mkdir();check_deadline(end)
    sealed_files,sealed_manifest=capture(sealed.snapshot.root,execution_deadline=end)
    if sealed_files!=files or sealed_manifest!=manifest:
        raise ValueError('candidate_snapshot_changed')
    publish_files(sealed_files,inputs/'candidate',execution_deadline=end)
    for name,data in {'test.patch':test_patch,'material_manifest.json':material_manifest,'config.json':encoded(config)}.items():
        check_deadline(end)
        with (inputs/name).open('xb') as stream:
            stream.write(data)
        check_deadline(end)
    inputs_sha=sha(capture(inputs,execution_deadline=end)[1])
    prepared=PreparedXarray4493Candidate(directory,baseline_root,task,policy,snapshot.tree_sha256,
        config['environment_sha256'],inputs_sha,sha(encoded(host_code)))
    validate_candidate_inputs(prepared,execution_deadline=end)
    return prepared


def validate_candidate_inputs(prepared,*,execution_deadline) -> None:
    end=execution_deadline;check_deadline(end)
    if type(prepared) is not PreparedXarray4493Candidate:
        raise ValueError('public_prepared_candidate_required')
    inputs=prepared.inputs
    files,manifest=capture(inputs,execution_deadline=end)
    if sha(manifest)!=prepared.inputs_sha256:
        raise ValueError('prepared_inputs_changed')
    _fixed_inputs(prepared.policy,prepared.task,files.get('test.patch'),files.get('material_manifest.json'))
    host_code=host_identity(execution_deadline=end)
    if sha(encoded(host_code))!=prepared.host_code_sha256:
        raise ValueError('host_implementation_changed')
    _,candidate_manifest=_candidate_files(prepared.baseline_root,inputs/'candidate',end)
    if sha(candidate_manifest)!=prepared.candidate_sha256:
        raise ValueError('candidate_snapshot_changed')
    config=_config(prepared.candidate_sha256,host_code)
    if (files.get('config.json')!=encoded(config) or prepared.environment_sha256!=config['environment_sha256']
            or {p.name for p in inputs.iterdir()}!={'candidate','test.patch','material_manifest.json','config.json'}):
        raise ValueError('prepared_configuration_changed')
    check_deadline(end)
