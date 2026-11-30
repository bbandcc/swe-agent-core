"""Fixed stdlib export payload and byte materialization; no Docker lifecycle."""
import base64
import json
from pathlib import Path,PurePosixPath
import re
from agent.workspace import WorkspacePathResolver,canonical_workspace_relative_path
from .profile import SOURCE,sha,check_deadline

EXPORT_SCRIPT=r'''
import base64,json,sys
from pathlib import Path
sys.path.insert(0,'/trusted')
from fixed_profile import SOURCE,tree
files,_,_,digest=tree(Path('/testbed'))
assert digest==SOURCE and len(files)==623
assert not any(n=='pytest' or n=='_pytest' or n.startswith('_pytest.') for n in sys.modules)
print(json.dumps({'repository_imported':False,'source_sha256':digest,
 'payload':{'tree_sha256':digest,'files':[[n,base64.b64encode(d).decode()] for n,d in sorted(files.items())]}}))
'''


def materialize_export(payload,destination,*,execution_deadline):
    """Validate every fixed-source byte before publishing a fresh destination.

    Checks bracket synchronous host I/O; they do not preempt a blocked syscall.
    Concurrent malicious host namespace writers require outer isolation.
    """
    check_deadline(execution_deadline)
    if (type(payload) is not dict or set(payload)!={'files','tree_sha256'}
            or payload['tree_sha256']!=SOURCE or type(payload['files']) is not list
            or len(payload['files'])!=623):raise ValueError('source_identity')
    files=[];seen=set();total=0;rows=[]
    for item in payload['files']:
        check_deadline(execution_deadline)
        if type(item) is not list or len(item)!=2:raise ValueError('source_entry')
        name,encoded=item
        if (type(name) is not str or not 0<len(name)<=4096 or '\\' in name
                or canonical_workspace_relative_path(name) is None or name=='.'
                or PurePosixPath(name).as_posix()!=name or name.casefold() in seen
                or any(p.endswith(('.',' ')) or re.fullmatch(r'(?i:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?',p)
                    or any(ord(c)<32 or 0xd800<=ord(c)<=0xdfff or c in '<>:"|?*' for c in p) for p in name.split('/'))
                or any(p.casefold()=='.git' for p in name.split('/'))
                or type(encoded) is not str or len(encoded)>8*1024*1024):raise ValueError('source_path')
        try:data=base64.b64decode(encoded,validate=True)
        except (ValueError,TypeError) as error:raise ValueError('source_encoding') from error
        check_deadline(execution_deadline);total+=len(data)
        if total>64*1024*1024:raise ValueError('source_size')
        seen.add(name.casefold());files.append((name,data));rows.append([name,len(data),sha(data)])
    if any('/'.join(name.casefold().split('/')[:i]) in seen
            for name,_ in files for i in range(1,len(name.split('/')))):
        raise ValueError('source_file_directory_collision')
    if sha(json.dumps(sorted(rows),separators=(',',':')).encode())!=SOURCE:raise ValueError('source_digest')
    check_deadline(execution_deadline);destination=Path(destination).absolute()
    if destination.exists():raise ValueError('destination_exists')
    if any(p.is_symlink() or p.is_junction() for p in (destination,*destination.parents)):
        raise ValueError('destination_link')
    destination.mkdir();check_deadline(execution_deadline);resolver=WorkspacePathResolver(destination)
    for name,data in files:
        check_deadline(execution_deadline);resolved=resolver.resolve_file(name,must_exist=False,allow_absolute=False)
        if not resolved.ok:raise ValueError('source_escape')
        # Preserve exact image names after the shared resolver has admitted the path.
        target=destination/name;target.parent.mkdir(parents=True,exist_ok=True);check_deadline(execution_deadline)
        with target.open('xb') as stream:stream.write(data)
        check_deadline(execution_deadline)
    return destination
