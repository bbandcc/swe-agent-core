"""Xarray execution preparation; C1 data objects and bytes stay unchanged."""
from dataclasses import dataclass
from pathlib import Path
from . import candidate
from .profile import MATERIAL_MANIFEST, sha, encoded, check_deadline
from .export import capture, publish_files
from .materials import copy_materials, validate_materials


@dataclass(frozen=True,slots=True)
class PreparedXarrayExecution:
    candidate: candidate.PreparedXarray4493Candidate
    execution_deadline: float
    environment_sha256: str
    inputs_sha256: str
    host_code_sha256: str

    @property
    def directory(self):return self.candidate.directory
    @property
    def inputs(self):return self.directory/'execution-inputs'
    @property
    def materials(self):return self.directory/'materials'
    @property
    def task(self):return self.candidate.task
    @property
    def candidate_sha256(self):return self.candidate.candidate_sha256
    @property
    def execution_admitted(self):return False


def host_identity(*,execution_deadline):
    end=execution_deadline;result=candidate.host_identity(execution_deadline=end)
    package=Path(__file__).resolve().parent;agent_root=package.parents[1]
    names=('execution.py','materials.py','container.py','runtime.py','guest.py','observer.py','result.py','cases.py',
        'archive.py','material_volume.py','material_volume_contract.py','material_volume_command.py')
    paths=[package/n for n in names]+[package.parent/n for n in ('native_nontls_profile.py','native_nontls_lease.py','native_nontls_container.py','native_log.py','native_sympy_log.py')]
    from agent.workspace import has_single_regular_file_link
    for path in paths:
        check_deadline(end)
        if not has_single_regular_file_link(path):raise ValueError('unsafe_xarray4493_implementation')
        result[path.relative_to(agent_root).as_posix()]=sha(path.read_bytes());check_deadline(end)
    return result


def _support(end):
    result={}
    for target,source in (('guest.py','guest.py'),('fixed_profile.py','profile.py'),
            ('fixed_runtime.py','runtime.py'),('observer.py','observer.py'),('cases.py','cases.py')):
        check_deadline(end);result[target]=Path(__file__).with_name(source).read_bytes();check_deadline(end)
    return result


def _config(prepared,support,identity):
    data={'entry_kind':'xarray4493-candidate-v2','execution_admitted':False,
        'candidate_sha256':prepared.candidate_sha256,'execution_deadline':prepared.execution_deadline,'candidate_environment_sha256':prepared.candidate.environment_sha256,
        'material_manifest_sha256':MATERIAL_MANIFEST,'support_sha256':{n:sha(d) for n,d in support.items()},
        'host_code':identity}
    environment={k:v for k,v in data.items() if k not in ('candidate_sha256','execution_deadline')}
    data['environment_sha256']=sha(encoded(environment))
    return data


def prepare_execution(snapshot,policy,*,baseline_root,task,test_patch,material_manifest,materials_root,directory,execution_deadline,
                      operation_deadline=None):
    """Prepare within A while preserving the original execution horizon E."""
    execution_end=execution_deadline;check_deadline(execution_end)
    end=execution_end if operation_deadline is None else operation_deadline
    check_deadline(end)
    if end<=0:raise ValueError('positive_xarray4493_operation_deadline_required')
    if end>execution_end:raise ValueError('original_xarray4493_deadline_not_extensible')
    c1=candidate.prepare_candidate(snapshot,policy,baseline_root=baseline_root,task=task,test_patch=test_patch,
        material_manifest=material_manifest,directory=directory,execution_deadline=end)
    check_deadline(end)
    copy_materials(materials_root,c1.directory/'materials',execution_deadline=end)
    check_deadline(end)
    support=_support(end);identity=host_identity(execution_deadline=end)
    provisional=PreparedXarrayExecution(c1,execution_end,'','','')
    config=_config(provisional,support,identity)
    files,_=capture(c1.inputs,execution_deadline=end)
    files['config.json']=encoded(config);files.update(support)
    publish_files(files,provisional.inputs,execution_deadline=end)
    inputs_sha=sha(capture(provisional.inputs,execution_deadline=end)[1])
    prepared=PreparedXarrayExecution(c1,execution_end,config['environment_sha256'],inputs_sha,sha(encoded(identity)))
    validate_candidate_inputs(prepared,execution_deadline=end)
    return prepared


def validate_candidate_inputs(prepared,*,execution_deadline):
    end=execution_deadline;check_deadline(end)
    if type(prepared) is not PreparedXarrayExecution:raise ValueError('public_xarray4493_execution_required')
    if end>prepared.execution_deadline:raise ValueError('original_xarray4493_deadline_not_extensible')
    candidate.validate_candidate_inputs(prepared.candidate,execution_deadline=end)
    validate_materials(prepared.materials,execution_deadline=end,strict_layout=True)
    support=_support(end);identity=host_identity(execution_deadline=end)
    if sha(encoded(identity))!=prepared.host_code_sha256:raise ValueError('host_implementation_changed')
    files,manifest=capture(prepared.inputs,execution_deadline=end)
    if sha(manifest)!=prepared.inputs_sha256:raise ValueError('execution_inputs_changed')
    original,_=capture(prepared.candidate.inputs,execution_deadline=end)
    config=_config(prepared,support,identity);expected={**original,**support,'config.json':encoded(config)}
    if files!=expected or prepared.environment_sha256!=config['environment_sha256']:
        raise ValueError('fixed_execution_configuration_changed')
    check_deadline(end)
