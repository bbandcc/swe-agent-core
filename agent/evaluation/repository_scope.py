"""Bounded public policy guidance; path enforcement remains independent.

Mechanism reference: Aider's explicit editable/read-only material distinction:
https://github.com/Aider-AI/aider/blob/5dc9490bb35f9729ef2c95d00a19ccd30c26339c/aider/coders/base_prompts.py#L318-L355
This input-contract repair is not evidence of better model task performance.
"""
import json

from agent.evaluation.repository_candidate import CandidatePolicy
from agent.workspace import WorkspaceAccessPolicy

MAX_SCOPE_BYTES=512


def inject_repository_scope(values,policy,access_policy):
    """Copy model inputs and prepend only publicly readable policy metadata.

    Hidden/oracle names are never serialized. The header must fit intact before
    the existing 1024-byte tree projection; oversized guidance fails locally.
    """
    projected=dict(values)
    if 'codebase_structure' not in projected:return projected
    if (type(policy) is not CandidatePolicy or type(access_policy) is not WorkspaceAccessPolicy
            or not isinstance(projected['codebase_structure'],str)):
        raise ValueError('Invalid public repository scope input')
    visible=WorkspaceAccessPolicy(hidden_paths=tuple(dict.fromkeys(
        (*access_policy.hidden_paths,*policy.protected_paths))),oracle_paths=access_policy.oracle_paths)
    public={'editable_prefixes':[p for p in policy.editable_prefixes if visible.check_read(p).allowed],
        'visible_immutable_prefixes':[p for p in policy.immutable_paths if visible.check_read(p).allowed],
        'test_trees_evaluator_owned':{p:p in policy.protected_paths for p in ('tests','testing')}}
    header=('[TRUSTED REPOSITORY SCOPE]\n'
        +json.dumps(public,ensure_ascii=False,separators=(',',':'))+'\n'
        'Workspace-root relative paths.\n'
        'Edit listed prefixes. Visible immutable paths and descendants are read-only.\n'
        'Hidden files and test oracles: no reads/writes.\n'
        'Evaluator-owned test trees: no creates/edits.\n'
        '[/TRUSTED REPOSITORY SCOPE]\n')
    if len(header.encode('utf-8'))>MAX_SCOPE_BYTES:
        # Preserve complete policy metadata; compact guidance before rejecting.
        header=('[TRUSTED REPOSITORY SCOPE]\n'
            +json.dumps(public,ensure_ascii=False,separators=(',',':'))+'\n'
            'Workspace-relative. Edit prefixes only; immutable paths/descendants read-only.\n'
            'Hidden/oracle access and owned-test creates/edits forbidden.\n'
            '[/TRUSTED REPOSITORY SCOPE]\n')
    if len(header.encode('utf-8'))>MAX_SCOPE_BYTES:
        raise ValueError('Public repository scope exceeds its byte limit')
    projected['codebase_structure']=header+projected['codebase_structure']
    return projected
