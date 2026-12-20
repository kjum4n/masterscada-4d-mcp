"""Opt-in local trusted snapshots. All editor sessions run on disposable copies."""
import json, os, re, shutil, uuid, copy
from pathlib import Path
from contextlib import contextmanager
from xml.etree import ElementTree as ET
from mcp.server.mcpserver.exceptions import ToolError
if __package__:from . import demo_store as store,demo_diagram as dg,demo_st as st,demo_bench
else:import demo_store as store,demo_diagram as dg,demo_st as st,demo_bench

root=store.lab/'native'
def check(ok,msg):
    if not ok:raise ToolError('Native: '+msg)

def files(folder):
    store.local(folder,directory=True)
    result={}
    for path in folder.rglob('*'):
        check(not path.is_junction() and not path.is_symlink(),'links forbidden')
        store.local(path,directory=path.is_dir())
        rel=path.relative_to(folder)
        if path.is_dir():
            check(rel.parts[0] in ('Res','Queries'),'unexpected subdirectory')
        else:
            check((len(rel.parts)==1 and (rel.name=='info.xml' or rel.name.casefold()==folder.name.casefold()+'.fdb')) or
                  (len(rel.parts)>1 and rel.parts[0]=='Res' and path.suffix.lower() in ('.gif','.png','.jpg','.jpeg','.bmp')),'unexpected file')
            result[rel.as_posix()]=path
    check('info.xml' in result and result['info.xml'].stat().st_size<262144,'metadata')
    m=ET.parse(result['info.xml'])
    check(m.findtext('ProjectName')==folder.name and m.findtext('StoreTypeName')=='FirebirdStore' and
          m.findtext('TypeName')=='MasterSCADA.Project.HMI' and m.findtext('ProjectConfiguration')=='MasterPLC','project type')
    check(len([p for p in result.values() if p.suffix.lower()=='.fdb'])==1,'one database required')
    return result

def manifest(folder):
    return {k:store.sha(v) for k,v in files(folder).items()}

def directory(job):
    check(bool(re.fullmatch('[0-9a-f]{32}',job)),'invalid revision')
    store.local(root,directory=True)
    dirs=list(store.local(root/job,directory=True).iterdir())
    check(len(dirs)==1,'one project required')
    return store.local(dirs[0],directory=True)

def head():
    path=root/'active.json'
    check(path.exists(),'stage a trusted offline copy with native_stage.py first')
    raw=store.local(path).read_bytes()
    data=json.loads(raw)
    rev=data['revision']
    check(re.fullmatch('[0-9a-f]{32}',rev) and store.local(root/(rev+'.json')).read_bytes()==raw,'receipt mismatch')
    return data

def publish(job,rows,parent=None,*,design_summary=None):
    folder=directory(job)
    meta=ET.parse(folder/'info.xml')
    data=dict(revision=job,files=manifest(folder),rows=rows,parent=parent)
    if design_summary is not None:data['design_summary']=design_summary
    if parent:
        h=head()
        check(h['revision']==parent,'stale revision')
        previous=ET.parse(directory(parent)/'info.xml')
        check(meta.findtext('ProjectGuid')==previous.findtext('ProjectGuid') and
              int(meta.findtext('ProjectVersion'))>int(previous.findtext('ProjectVersion')),'unexpected project identity or version')
        check(data['files'].keys()==h['files'].keys() and
              all(h['files'][k]==v for k,v in data['files'].items() if k.startswith('Res/')),'resources changed')
    else:check(not os.path.lexists(root/'active.json'),'already staged')
    # The pointer is the only commit point. An abandoned receipt would keep
    # scratch() from reclaiming a full project copy after a failed commit.
    payload=json.dumps(data).encode('ascii')
    check(len(payload)<=32*1024**2,'receipt too large')
    receipt=root/(job+'.json')
    pointer=root/'active.json'
    tmp=root/(uuid.uuid4().hex+'.tmp')
    owned=[]
    try:
        for path in (tmp,receipt):
            with path.open('xb') as out:
                owned.append(path)
                out.write(payload)
                out.flush()
                os.fsync(out.fileno())
            check(store.local(path).read_bytes()==payload,'receipt verification failed')
        if parent:check(head()==h,'revision changed during commit')
        else:check(not os.path.lexists(pointer),'already staged')
        os.replace(tmp,pointer)
    except BaseException:
        # Never remove a receipt once the new pointer has become visible,
        # including an interruption immediately after the rename.
        for path in owned:
            if not os.path.lexists(path):continue
            if path==receipt and os.path.lexists(pointer):
                try:
                    if json.loads(store.local(pointer).read_bytes())['revision']==job:continue
                except (OSError,ValueError,KeyError,TypeError,ToolError):
                    continue
            store.local(path).unlink()
        raise
    return data

@contextmanager
def scratch(source,expected=None):
    paths=files(source)
    check(shutil.disk_usage(root).free>sum(p.stat().st_size for p in paths.values())+2*1024**3,'insufficient disk space')
    job=uuid.uuid4().hex
    dest=root/job/source.name
    (root/job).mkdir()
    try:
        dest.mkdir()
        (dest/'Queries').mkdir()
        for k,p in paths.items():
            (dest/k).parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(p,dest/k)
        check(manifest(dest)==(expected if expected is not None else manifest(source)),'snapshot changed')
        yield job
    finally:
        if not (root/(job+'.json')).exists():
            shutil.rmtree(store.local(root/job,directory=True))

def catalog(language=None,query='',offset=0,limit=25):
    check(0<=offset and 1<=limit<=100,'pagination')
    h=head()
    rows=[r for r in h['rows'] if (not language or r['language']==language) and query.casefold() in r['name'].casefold()]
    return dict(revision=h['revision'],parent=h['parent'],total=len(rows),items=rows[offset:offset+limit])

def changes(snapshot,target,value):
    check(target in snapshot['targets'],'target is wired, inherited or unsupported')
    after=copy.deepcopy(snapshot)
    def walk(nodes):
        for n in nodes:
            yield n['id'],n
            for p in n['ports'] or []:yield p['port']['id'],p
            yield from walk(n['children'] or [])
    item=dict(walk(after['nodes']))[target]
    field=item['field']
    if field in ('Contact','Coil'):
        check(value in ('None','Inverse') and item['value'] in ('None','Inverse'),'only normal and inverted modes')
    else:
        match=re.fullmatch(r'T#([1-9][0-9]{0,5})ms' if field=='pt' else r'([1-9][0-9]{0,5})',value)
        check(match and int(match[1])<=(32767 if field=='pv' else 600000),'invalid positive literal')
    delta=dict(target=target,field=field,expected=item['value'],value=value)
    item['value']=value
    return delta,after

def action(mode,revision,program,target=None,value=None,token=None,*,frames=None,windows=None):
    if mode in ('test','vector_test','sequence_test'):check(os.getenv('MS4D_TRUSTED_TEST_HOST')=='1','Runtime disabled')
    with store.editor_lock():
        h=head()
        check(h['revision']==revision,'stale revision')
        check(any(r['id']==program for r in h['rows']),'unknown program')
        with scratch(directory(revision),h['files']) as job:
            def run(**kw):
                return store.invoke(job,'native',dict(job=job,id=program,**kw))
            before=run()
            digest=st.digest(before)
            info=dict(revision=revision,program=program,snapshot_id=digest)
            if mode=='read':return dict(info,diagram=before)
            if mode=='test':return dict(info,**bench(before))
            if mode in ('sequence','sequence_compile','sequence_test'):
                if __package__:from . import native_vectors
                else:import native_vectors
                summary,req,judge,finish=native_vectors.sequence(before,frames,windows)
                plan=st.digest([store.VERSION,revision,digest,[f.model_dump() for f in frames],[w.model_dump() for w in windows or []]])
                if mode=='sequence':return dict(info,plan_id=plan,compiled=False,**summary)
                if mode=='sequence_compile':
                    proof=bench(before,(req,judge,finish),compile_only=True)
                    return dict(info,plan_id=plan,**summary,**proof)
                check(token==plan,'sequence plan mismatch')
                return dict(info,plan_id=plan,**bench(before,(req,judge,finish)))
            if mode in ('vectors','vector_test'):
                if __package__:from . import native_vectors
                else:import native_vectors
                table,req,judge,finish=native_vectors.vectors(before)
                if mode=='vectors':return dict(info,**table)
                return dict(info,table=table,**bench(before,(req,judge,finish)))
            delta,after=changes(before,target,value)
            plan=st.digest([store.VERSION,revision,h['files'],digest,delta])
            if mode=='plan':return dict(info,plan_id=plan,change=delta,unchanged=before==after)
            check(mode=='apply' and token==plan,'plan mismatch')
            if before==after:return dict(info,status='unchanged')
            check(run(**delta)==before,'program changed before edit')
            saved=run()
            check(saved==after,'unexpected readback, discarding stage')
            publish(job,h['rows'],revision)
            return dict(revision=job,parent=revision,change=delta,reopened=True,snapshot_id=st.digest(saved),
                        status='saved',compiled=False,diagram=saved)


def fixture(d):
    if __package__:from . import native_replay as replay
    else:import native_replay as replay
    if __package__:from . import native_signals
    else:import native_signals
    if d['language']=='LAD':return replay.ladder(d)
    if any(x['type']=='LREAL_TO_LINT' for x in d['nodes']):return native_signals.convert(d)
    if any(x['type'] in ('TON','TOF','TP','CTU','R_TRIG','F_TRIG') for x in d['nodes']):return native_signals.stateful(d)
    return replay.arithmetic(d)

def bench(d,replay=None,*,compile_only=False):
    if replay is None:
        req,judge=fixture(d)
        finish=118
    else:req,judge,finish=replay
    source,base=store.checked('baseline')
    with store.stage_from(source,base['sha256']) as stage:
        created=store.invoke(stage.name,'apply',req)
        check(all(created['results'][idx]['created'] for idx in [1,-1]),'fresh test object required')
        saved=store.invoke(stage.name,'verify',req)
        check(not saved['changed'],'fixture readback failed')
        folder=st.build(store,stage)
        if compile_only:
            return dict(compiled=True,source_project_executed=False,runtime_started=False,plc_connections=0,imitation=True)
        outputs=[[p['id'],p['name'],p['type']] for p in saved['results'][1]['parameters']]
        result=demo_bench.run(store,folder,outputs,{'finish':[0,finish]}, {},judge=judge)
        return dict(scope='isolated reconstruction in Examples',source_project_executed=False,compiled=True,
                    plc_connections=0,runtime=result)
