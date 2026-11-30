"""Fixed full-tree Seaborn material data; no author input or execution grant."""
from dataclasses import asdict,dataclass
import json
from pathlib import Path
import shutil
from agent.evaluation.repository_candidate import CandidatePolicy,RepositoryCandidateSnapshot,freeze_candidate
from agent.evaluation.repository_observer import capture_tree,tree_fingerprint
from agent.evaluation.native_task_spec import NativeTaskSpec
from agent.workspace import has_single_regular_file_link
from .profile import ARGV,BASE,BASELINE,IMAGE,PINS,POLICY,SOURCE,SPEC,TEST_PATCH,VERSION_SHA,encoded,hidden,sha,check_deadline


@dataclass(frozen=True,slots=True)
class PreparedSeabornCandidate:
    directory:Path
    baseline_root:Path
    task:NativeTaskSpec
    policy:CandidatePolicy
    candidate_sha256:str
    environment_sha256:str
    inputs_sha256:str
    host_code_sha256:str

    @property
    def inputs(self):return self.directory/'inputs'


def fixed_policy():
    return CandidatePolicy(editable_prefixes=tuple(POLICY['editable_prefixes']),
        protected_paths=tuple(POLICY['protected_paths']),immutable_paths=tuple(POLICY['immutable_paths']),
        max_entries=POLICY['max_entries'],max_total_bytes=POLICY['max_total_bytes'],max_changed_bytes=POLICY['max_changed_bytes'])


def host_identity(*,execution_deadline=None):
    """Actual agent-relative files work in a checkout and an installed wheel."""
    package=Path(__file__).resolve().parent;agent_root=package.parents[1]
    names=('__init__.py','profile.py','view.py','export.py','candidate.py','guest.py','runtime.py','result.py','container.py')
    shared=('__init__.py','native_source_view.py','repository_candidate.py','repository_observer.py',
        'native_task_spec.py','benchmark_manifest.py','native_seaborn_runner.py','native_observer.py',
        'native_result.py','native_receipts.py','native_graph.py','native_runner.py','native_log.py','native_sympy_log.py','native_nontls_profile.py','native_nontls_lease.py','native_nontls_container.py')
    paths=[package/n for n in names]+[package.parent/n for n in shared]
    paths += [agent_root/'__init__.py']+[agent_root/'workspace'/n for n in ('__init__.py','paths.py','policy.py')]
    result={}
    for path in sorted(paths):
        if execution_deadline is not None:check_deadline(execution_deadline)
        if not has_single_regular_file_link(path):raise ValueError('unsafe_seaborn_implementation')
        result[path.relative_to(agent_root).as_posix()]=sha(path.read_bytes())
        if execution_deadline is not None:check_deadline(execution_deadline)
    return result


def _support(end):
    result={}
    for target,source in (('fixed_profile.py','profile.py'),('guest.py','guest.py'),('fixed_runtime.py','runtime.py')):
        check_deadline(end);result[target]=Path(__file__).with_name(source).read_bytes();check_deadline(end)
    return result


def _config(candidate_sha,support,host_code):
    support_sha={name:sha(data) for name,data in support.items()}
    environment=sha(encoded({'image':IMAGE,'source':SOURCE,'baseline':BASELINE,'spec':SPEC,'policy':POLICY,
        'dependencies':PINS,'test_patch':TEST_PATCH,'argv':ARGV,'support':support_sha,'host_code':host_code}))
    return {'execution_admitted':False,'entry_kind':'seaborn-candidate-v1','base_commit':BASE,'image':IMAGE,'source_sha256':SOURCE,
        'baseline_sha256':BASELINE,'task_spec_sha256':SPEC,'policy':POLICY,'candidate_sha256':candidate_sha,
        'test_patch_sha256':TEST_PATCH,'dependencies':PINS,'argv':ARGV,'environment_sha256':environment,'support_sha256':support_sha}


def prepare_candidate(snapshot,policy,*,baseline_root,task,test_patch,directory,execution_deadline):
    """Prepare fixed bytes under the caller's original end, never a new budget."""
    end=execution_deadline;check_deadline(end)
    if type(policy) is not CandidatePolicy or policy!=fixed_policy():raise ValueError('fixed_complete_policy_required')
    if type(snapshot) is not RepositoryCandidateSnapshot:raise ValueError('public_frozen_snapshot_required')
    if type(task) is not NativeTaskSpec or sha(encoded(asdict(task)))!=SPEC:raise ValueError('fixed_task_spec_required')
    if type(test_patch) is not bytes or sha(test_patch)!=TEST_PATCH:raise ValueError('test_patch_identity')
    baseline_root=Path(baseline_root).absolute();baseline_sha=tree_fingerprint(baseline_root);check_deadline(end)
    if baseline_sha!=BASELINE:raise ValueError('complete_model_baseline_identity')
    for count,path in enumerate(snapshot.root.rglob('*')):
        check_deadline(end)
        if count>=4096 or hidden(path.relative_to(snapshot.root).as_posix()):raise ValueError('protected_candidate_path')
    files,manifest=capture_tree(snapshot.root);check_deadline(end)
    baseline_files,_=capture_tree(baseline_root);check_deadline(end)
    if sha(manifest)!=snapshot.tree_sha256 or manifest!=snapshot.manifest_bytes or sha(snapshot.patch)!=snapshot.patch_sha256:
        raise ValueError('candidate_snapshot_changed')
    for name in set(files)|set(baseline_files):
        check_deadline(end);basename=Path(name).name.casefold();changed=files.get(name)!=baseline_files.get(name)
        if changed and (basename in ('conftest.py','pyproject.toml','setup.cfg','setup.py','tox.ini','pytest.ini')
                or basename.startswith('test_') or basename.endswith('_test.py')):raise ValueError('additional_test_or_configuration')
    if sha(files.get('seaborn/__init__.py',b''))!=VERSION_SHA:raise ValueError('immutable_version_identity')
    directory=Path(directory).absolute()
    if (directory.exists() or any(p.is_symlink() or p.is_junction() for p in (directory,*directory.parents))
            or any(a==directory or a in directory.parents or directory in a.parents for a in (baseline_root,snapshot.root))):
        raise ValueError('fresh_disjoint_preparation_required')
    check_deadline(end);directory.mkdir();check_deadline(end)
    sealed=freeze_candidate(baseline_root,snapshot.root,policy,directory/'sealed');check_deadline(end)
    if not sealed.ok:raise ValueError('candidate_public_seal:'+str(sealed.error_code))
    if any(getattr(sealed.snapshot,n)!=getattr(snapshot,n) for n in ('manifest_bytes','entries','changes','patch')):
        raise ValueError('candidate_public_seal_identity')
    check_deadline(end);inputs=directory/'inputs';inputs.mkdir();check_deadline(end)
    shutil.copytree(sealed.snapshot.root,inputs/'candidate');check_deadline(end)
    support=_support(end);host_code=host_identity(execution_deadline=end);config=_config(snapshot.tree_sha256,support,host_code)
    for name,data in {'test.patch':test_patch,**support,'config.json':encoded(config)}.items():
        check_deadline(end)
        with (inputs/name).open('xb') as stream:stream.write(data)
        check_deadline(end)
    inputs_sha=tree_fingerprint(inputs);check_deadline(end)
    prepared=PreparedSeabornCandidate(directory,baseline_root,task,policy,snapshot.tree_sha256,
        config['environment_sha256'],inputs_sha,sha(encoded(host_code)))
    with (directory/'prepared.json').open('xb') as stream:
        stream.write(encoded({'candidate_sha256':prepared.candidate_sha256,
            'environment_sha256':prepared.environment_sha256,'inputs_sha256':inputs_sha,'host_code':host_code}))
    check_deadline(end);validate_candidate_inputs(prepared,execution_deadline=end)
    return prepared


def validate_candidate_inputs(prepared,*,execution_deadline):
    end=execution_deadline;check_deadline(end)
    if type(prepared) is not PreparedSeabornCandidate:raise ValueError('public_prepared_candidate_required')
    if (type(prepared.policy) is not CandidatePolicy or prepared.policy!=fixed_policy()
            or type(prepared.task) is not NativeTaskSpec or sha(encoded(asdict(prepared.task)))!=SPEC):raise ValueError('fixed_preparation_changed')
    host_code=host_identity(execution_deadline=end)
    if sha(encoded(host_code))!=prepared.host_code_sha256:raise ValueError('host_implementation_changed')
    baseline_sha=tree_fingerprint(prepared.baseline_root);check_deadline(end)
    if baseline_sha!=BASELINE:raise ValueError('complete_model_baseline_identity')
    inputs_sha=tree_fingerprint(prepared.inputs);check_deadline(end)
    if inputs_sha!=prepared.inputs_sha256:raise ValueError('prepared_inputs_changed')
    if {p.name for p in prepared.inputs.iterdir()}!={'fixed_profile.py','guest.py','fixed_runtime.py','config.json','candidate','test.patch'}:
        raise ValueError('unexpected_candidate_input')
    check_deadline(end)
    support=_support(end)
    for name,expected in support.items():
        check_deadline(end);actual=(prepared.inputs/name).read_bytes();check_deadline(end)
        if actual!=expected:raise ValueError('fixed_support_identity')
    check_deadline(end);test_patch=(prepared.inputs/'test.patch').read_bytes();check_deadline(end)
    if sha(test_patch)!=TEST_PATCH:raise ValueError('fixed_test_patch_identity')
    candidate_sha=tree_fingerprint(prepared.inputs/'candidate');check_deadline(end)
    if candidate_sha!=prepared.candidate_sha256:raise ValueError('candidate_snapshot_changed')
    config=_config(prepared.candidate_sha256,support,host_code)
    stored=json.loads((prepared.inputs/'config.json').read_bytes());check_deadline(end)
    if stored!=config or prepared.environment_sha256!=config['environment_sha256']:
        raise ValueError('prepared_configuration_changed')
