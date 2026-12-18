"""Isolated local Examples store. Only a checked pointer makes a revision visible."""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from xml.etree import ElementTree as ET
import hashlib
import json
import msvcrt
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from mcp.server.mcpserver.exceptions import ToolError

root = Path(__file__).resolve().parent.parent / 'work'
lab = root / 'dev8' / 'lab'
lock = Lock()
FILES = ('Examples.fdb','info.xml')
MAX_REVISIONS=4096  # Includes baseline and every rollback.
MAX_RECEIPT_BYTES=262144
DEMO_GUID = '1b337372-d37d-4a4d-bdc2-deac995d90cc'
if __package__:
    from .demo_package import VERSION
else:
    from demo_package import VERSION


def local(path, *, directory=False):
    if (not path.is_relative_to(lab) or path.resolve() != path or
        (not path.is_dir() if directory else not path.is_file() or path.stat().st_nlink != 1)):
        raise ToolError('Expected an independent lab directory or file: '+path.name)
    return path


def sha(path):
    with local(path).open('rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()


def digest(folder):
    return hashlib.sha256(''.join(sha(folder/name) for name in FILES).encode()).hexdigest()


def metadata(folder):
    file=local(folder/'info.xml')
    if file.stat().st_size>262144:
        raise ToolError('Oversized project metadata')
    data=ET.parse(file)
    fields={'ProjectName':'Examples','ProjectGuid':DEMO_GUID,'StoreTypeName':'FirebirdStore',
            'TypeName':'MasterSCADA.Project.HMI','ProjectConfiguration':'MasterPLC'}
    if any(data.findtext(k)!=v for k,v in fields.items()):
        raise ToolError('Only the trusted local Examples project is supported')
    version=data.findtext('ProjectVersion','')
    if not version.isdigit():
        raise ToolError('Invalid Examples version')
    return version


def folder_for(revision):
    if revision=='baseline':
        folder=lab/'baseline'
    elif re.fullmatch('[0-9a-f]{32}',revision):
        folder=lab/'jobs'/revision/'Examples'
    else:
        raise ToolError('Invalid revision')
    local(folder,directory=True)
    for name in FILES:
        local(folder/name)
    if {p.name for p in folder.iterdir()}!={*FILES,'Queries'} or any(local(folder/'Queries',directory=True).iterdir()):
        raise ToolError('Unexpected project files. Use an independent copy in the IDE.')
    metadata(folder)
    return folder


def pointer():
    return local(lab/'current.txt').read_text(encoding='ascii').strip()


def current():
    rev=pointer()
    return rev,folder_for(rev)


@contextmanager
def editor_lock(attempts=1):
    if not (lab/'current.txt').is_file():
        raise ToolError('Prepare the isolated Examples lab with setup.ps1')
    local(lab,directory=True)
    local(lab/'jobs',directory=True)
    key=lab/'editor.lock'
    with lock:
        if os.path.lexists(key):
            local(key)
        with key.open('a+b') as fp:
            fp.seek(0)
            for attempt in range(max(1,attempts)):
                try:
                    msvcrt.locking(fp.fileno(),msvcrt.LK_NBLCK,1)
                    break
                except OSError as exc:
                    if attempt+1>=attempts:
                        raise ToolError('Another demo operation is active, retry later') from exc
                    from time import sleep
                    sleep(.1)
            try:
                yield
            finally:
                fp.seek(0)
                msvcrt.locking(fp.fileno(),msvcrt.LK_UNLCK,1)


def unique_fields(pairs):
    value=dict(pairs)
    if len(value)!=len(pairs):raise ValueError('Duplicate field')
    return value


def reject_constant(value):
    raise ValueError('Invalid numeric constant')


def receipt(rev):
    if rev=='baseline':
        return dict(revision=rev,parent=None,action='baseline',version=metadata(folder_for(rev)),
                    sha256=local(lab/'baseline.sha256').read_text(encoding='ascii').strip())
    if not re.fullmatch('[0-9a-f]{32}',rev):
        raise ToolError('Invalid revision')
    path=local(lab/'jobs'/rev/'revision.json')
    try:
        if path.stat().st_size>MAX_RECEIPT_BYTES:raise ValueError('Size')
        rec=json.loads(path.read_text(encoding='utf8'),object_pairs_hook=unique_fields,parse_constant=reject_constant)
        if (not isinstance(rec,dict) or rec['revision']!=rev or
            not re.fullmatch('baseline|[0-9a-f]{32}',rec['parent']) or
            not re.fullmatch('[0-9]+',rec['version']) or rec['action'] not in ('apply','rollback')):
            raise ValueError('Identity')
        stamp=datetime.fromisoformat(rec['created_utc'])
        if stamp.utcoffset()!=timezone.utc.utcoffset(None):raise ValueError('Expected UTC')
        for field in ('sha256','parent_sha256','plan_id','content_id','scenario_sha256'):
            if field in ('sha256','parent_sha256') or field in rec:
                if not re.fullmatch('[0-9a-f]{64}',rec[field]):raise ValueError('Digest')
        if rec['action']=='rollback':
            if not re.fullmatch('baseline|[0-9a-f]{32}',rec['restored_from']):raise ValueError('Restore source')
        elif 'restored_from' in rec:raise ValueError('Unexpected restore source')
        if {'steps','changed_steps','operations'} & rec.keys():
            if (type(rec['steps']) is not int or type(rec['changed_steps']) is not int or
                not 1<=rec['changed_steps']<=rec['steps']<=64 or not isinstance(rec['operations'],list) or
                len(rec['operations'])!=rec['steps'] or not all(isinstance(x,str) and x for x in rec['operations'])):
                raise ValueError('Step counts')
        if ('scenario' in rec)!=('scenario_sha256' in rec):raise ValueError('Incomplete scenario')
        if 'scenario' in rec and rec['scenario'] not in ('station','reserve'):raise ValueError('Unknown scenario')
        return rec
    except (ValueError,TypeError,KeyError,OSError,OverflowError,RecursionError) as exc:
        raise ToolError('Malformed revision record: '+rev) from exc


def checked(rev):
    path=folder_for(rev)
    rec=receipt(rev)
    if digest(path)!=rec['sha256'] or metadata(path)!=rec['version']:
        raise ToolError('Revision integrity check failed: '+rev)
    return path,rec


def require_current(expected):
    rev=pointer()
    if expected is not None and expected!=rev:
        raise ToolError('Stale revision. Read demo_status and plan again.')
    return rev,*checked(rev)


def timeline(expected=None):
    """Validate the metadata chain. Full hashes are checked for the snapshots read."""
    head=pointer()
    if expected is not None and expected!=head:
        raise ToolError('Stale revision. Read demo_status and plan again.')
    rev=head
    rows={}
    parent_hash=None
    while rev:
        if rev in rows:
            raise ToolError('Cyclic history')
        if len(rows)>=MAX_REVISIONS:
            raise ToolError(f'History exceeds {MAX_REVISIONS} revisions')
        try:
            rec=receipt(rev)
            if not re.fullmatch('[0-9a-f]{64}',rec['sha256']):
                raise ToolError('Invalid digest in revision record')
            if parent_hash is not None and parent_hash!=rec['sha256']:
                raise ToolError('History parent integrity check failed')
            if rev!='baseline':
                parent_hash=rec['parent_sha256']
                if not re.fullmatch('[0-9a-f]{64}',parent_hash):
                    raise ToolError('Invalid parent digest')
            rows[rev]=rec
            rev=rec['parent']
        except (ValueError,TypeError,KeyError,OSError) as exc:
            raise ToolError('Malformed revision record') from exc
    if 'baseline' not in rows:
        raise ToolError('Missing baseline in history')
    for rec in rows.values():
        if rec['action']=='rollback':verify_restore(rec,rows)
    return head,rows


def verify_restore(rec,rows):
    # A rollback restores the direct parent of its previous head. Undoing a rollback
    # therefore reproduces the snapshot that was active immediately before it.
    target_id=rows[rec['parent']]['parent']
    target=rows.get(target_id)
    if (not target or target_id!=rec['restored_from'] or rec['sha256']!=target['sha256']
        or rec['version']!=target['version']):
        raise ToolError('Rollback record does not match its source')


def ensure_capacity(rows):
    if len(rows)>=MAX_REVISIONS:
        raise ToolError(f'History limit reached ({MAX_REVISIONS} revisions). No new revision can be committed.')


def history(limit,offset=0,expected=None):
    head,rows=timeline(expected)
    end=offset+limit
    return dict(current=head,items=list(rows.values())[offset:end],total=len(rows),
                has_more=len(rows)>end,next_offset=end if len(rows)>end else None)


def snapshots(revisions,expected=None):
    head,rows=timeline(expected)
    if any(rev not in rows for rev in revisions):
        raise ToolError('Revision is not in committed demo history')
    selected={}
    for rev in dict.fromkeys((head,*revisions)):
        path,rec=checked(rev)
        if rec!=rows[rev]:
            raise ToolError('History changed during validation')
        selected[rev]=(path,rec)
    return head,selected


@contextmanager
def stage_from(source,expected_hash):
    jobs=local(lab/'jobs',directory=True)
    if shutil.disk_usage(jobs).free<2*1024**3:
        raise ToolError('Need 2 GiB free disk space')
    stage=jobs/uuid.uuid4().hex
    stage.mkdir()
    try:
        dest=stage/'Examples'
        dest.mkdir()
        (dest/'Queries').mkdir()
        for name in FILES:
            shutil.copyfile(local(source/name),dest/name)
        if digest(dest)!=expected_hash:
            raise ToolError('Source changed while copying')
        yield stage
    finally:
        # The pointer replacement is the only commit point, even on interruption.
        if pointer()!=stage.name:
            if stage.parent!=lab/'jobs' or not re.fullmatch('[0-9a-f]{32}',stage.name):
                raise ToolError('Unexpected temporary job')
            shutil.rmtree(local(stage,directory=True))


def write_new(path,data):
    with path.open('x',encoding='utf-8',newline='\n') as out:
        out.write(data)
        out.flush()
        os.fsync(out.fileno())


def publish(stage,base,action,*,verified_hash=None,**extra):
    # Caller holds editor_lock. Check the chain both before preparing the receipt
    # and immediately before replacing the pointer. Never hash unrelated old DBs.
    if stage.parent!=lab/'jobs' or not re.fullmatch('[0-9a-f]{32}',stage.name):
        raise ToolError('Unexpected temporary job')
    head,rows=timeline(base['revision'])
    if rows[head]!=base or stage.name in rows:raise ToolError('Revision changed, retry')
    ensure_capacity(rows)
    dest=folder_for(stage.name)
    rec=dict(revision=stage.name,parent=head,action=action,version=metadata(dest),
             sha256=digest(dest),parent_sha256=base['sha256'],
             created_utc=datetime.now(timezone.utc).isoformat(),**extra)
    if verified_hash is not None and verified_hash!=rec['sha256']:
        raise ToolError('Verified snapshot changed before commit')
    if action=='rollback':verify_restore(rec,rows)
    write_new(stage/'revision.json',json.dumps(rec,ensure_ascii=False,sort_keys=True,allow_nan=False))
    write_new(stage/'next.txt',stage.name)
    if timeline(head)[1]!=rows or checked(head)[1]!=base:
        raise ToolError('History changed before commit')
    if action=='rollback' and checked(rec['restored_from'])[1]!=rows[rec['restored_from']]:
        raise ToolError('Rollback source changed before commit')
    if checked(stage.name)[1]!=rec:
        raise ToolError('Staged revision record changed before commit')
    if local(stage/'next.txt').read_bytes()!=stage.name.encode('ascii') or pointer()!=head:
        raise ToolError('Revision pointer changed before commit')
    os.replace(stage/'next.txt',lab/'current.txt')
    return rec


def rollback(expected,dry_run,expected_restore_sha256=None):
    with editor_lock():
        rev,rows=timeline(expected)
        _,base=checked(rev)
        if base!=rows[rev]:raise ToolError('History changed during rollback')
        if not base['parent']:
            raise ToolError('Baseline has no parent')
        target,rec=checked(base['parent'])
        if rec!=rows[base['parent']] or rec['sha256']!=base['parent_sha256']:
            raise ToolError('Parent integrity check failed')
        if expected_restore_sha256 is not None and expected_restore_sha256!=rec['sha256']:
            raise ToolError('Restore digest mismatch. Request a fresh rollback preview.')
        answer=dict(project='demo',previous=rev,restore_from=base['parent'],version=rec['version'],
                    previous_sha256=base['sha256'],restore_sha256=rec['sha256'],
                    history_before=len(rows),revision_limit=MAX_REVISIONS)
        if dry_run:
            return dict(answer,status='preview',revision=rev,has_capacity=len(rows)<MAX_REVISIONS)
        ensure_capacity(rows)
        with stage_from(target,rec['sha256']) as stage:
            publish(stage,base,'rollback',restored_from=rec['revision'],verified_hash=rec['sha256'])
            return dict(answer,status='restored',revision=stage.name)


def invoke(job,mode,request):
    if mode not in ('apply','verify','compile','native','report_sample','period_export','period_sums','check_filters') or not re.fullmatch('[0-9a-f]{32}',job):
        raise ToolError('Invalid local operation')
    binary=local(lab/'bin',directory=True)
    local(binary/'Probe.dll')
    command=[str(Path(os.environ.get('ProgramFiles',r'C:\Program Files'))/'dotnet'/'dotnet.exe')]
    if mode=='compile':
        command.extend(['exec','--depsfile','ms4d.deps.json'])
    command.extend(['Probe.dll',mode])
    try:
        result=subprocess.run(command,cwd=binary,env={**os.environ,'MS4_JOB':job},
            input=json.dumps(request).encode(),capture_output=True,timeout=180,
            creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired as exc:
        raise ToolError('C# operation timed out, revision unchanged') from exc
    lines=result.stdout.decode('utf8','replace').splitlines()
    if result.returncode or not lines or not lines[-1].startswith('MCP_RESULT '):
        reason=result.stderr.decode('utf8','replace').strip().splitlines()
        raise ToolError((reason or ['C# process failed'])[0][:400])
    return json.loads(lines[-1][11:])
