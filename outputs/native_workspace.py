"""Local native project history, report sets and reversible edits."""
from collections import Counter
from xml.etree import ElementTree as ET
from typing import Annotated
from pydantic import Field,StrictInt
import json,os,re,uuid
if __package__:from . import existing_reports as er
else:import existing_reports as er
m,n,p,store,check=er.m,er.n,er.p,er.store,er.check
Id=Annotated[StrictInt,Field(gt=0,lt=2**63)]

def active(rev):
    h=n.head()
    check(h['revision']==rev,'stale native revision')
    return h

def receipt(rev):
    check(re.fullmatch('[a-f0-9]{32}',rev or ''),'invalid revision')
    f=store.local(n.root/(rev+'.json'))
    check(f.stat().st_size<32*1024**2,'receipt too large')
    raw=f.read_bytes()
    data=json.loads(raw,object_pairs_hook=store.unique_fields)
    check(data['revision']==rev,'invalid receipt')
    return data,raw

def info(h,verify=False):
    folder=n.directory(h['revision'])
    meta=store.local(folder/'info.xml')
    check(meta.stat().st_size<262144 and h['files']['info.xml']==store.sha(meta),'metadata changed')
    if verify:check(n.manifest(folder)==h['files'],'project hash mismatch')
    xml=ET.parse(meta)
    guid=xml.findtext('ProjectGuid')
    check(guid,'missing project identity')
    return dict(revision=h['revision'],parent=h['parent'],name=xml.findtext('ProjectName'),
                project_guid=guid,version=int(xml.findtext('ProjectVersion')),programs=len(h['rows']),
                files=len(h['files']),bytes=sum(x.stat().st_size for x in n.files(folder).values()),verified=verify)

def history(rev,limit,verify):
    check(1<=limit<=32,'history limit')
    with store.editor_lock():
        h=active(rev)
        lineage=[];seen=set()
        while h and len(lineage)<limit:
            check(h['revision'] not in seen,'history cycle')
            seen.add(h['revision'])
            current=info(h,verify and not lineage)
            if lineage:check(current['project_guid']==lineage[0]['project_guid'],'history project mismatch')
            lineage.append(current)
            if not h['parent']:break
            if not (n.root/(h['parent']+'.json')).exists():break
            h=receipt(h['parent'])[0]
        children=[]
        for path in n.root.glob('*.json'):
            if not re.fullmatch('[a-f0-9]{32}',path.stem):continue
            child=receipt(path.stem)[0]
            if child['parent']==rev:children.append(path.stem)
        return dict(revision=rev,lineage=lineage,children=sorted(children),earlier=lineage[-1]['parent'])

def switch(rev,target,plan_id=None):
    with store.editor_lock():
        h=active(rev)
        to,raw=receipt(target)
        check(rev!=target and (h['parent']==target or to['parent']==rev),'select a direct parent or child')
        a,b=info(h,True),info(to,True)
        check(a['project_guid']==b['project_guid'] and a['name']==b['name'],'different project')
        token=m.signature([store.VERSION,'switch',h,to])
        if plan_id is not None:
            check(plan_id==token,'revision plan mismatch')
            path=n.root/'active.json'
            tmp=n.root/(uuid.uuid4().hex+'.tmp')
            try:
                store.write_new(tmp,raw.decode('utf8'))
                check(store.local(tmp).read_bytes()==raw and active(rev)==h,'pointer mismatch')
                os.replace(tmp,path)
            finally:
                if tmp.exists():tmp.unlink()
        return dict(revision=target if plan_id is not None else rev,previous=a,target=b,plan_id=token,
                    switched=plan_id is not None,direction='undo' if h['parent']==target else 'redo')

class Target(p.Strict):
    report:Id
    edit:er.Patch

class Batch(p.Strict):
    targets:list[Target]=Field(min_length=1,max_length=24,description='One typed patch per distinct report. Reuse a template only for compatible reports.')

def unique(ids,limit=64):
    check(1<=len(ids)<=limit and len(set(ids))==len(ids) and all(type(i) is int and 0<i<2**63 for i in ids),'duplicate or invalid IDs')

def bundle(job,ids,changes=None,tolerate=False):
    unique(ids)
    req=[dict(report=i,changes=changes[i] if changes else None) for i in ids]
    result=store.invoke(job,'native',dict(job=job,bundle=req,tolerate=tolerate))
    check([v['id'] for v in result]==ids,'report set mismatch')
    return result

def batch(rev,spec,plan_id=None):
    ids=[t.report for t in spec.targets]
    unique(ids,24)
    changes={t.report:er.validate(t.edit) for t in spec.targets}
    with store.editor_lock():
        h=active(rev)
        token=m.signature([store.VERSION,'report-set',rev,h['files'],spec.model_dump()])
        if plan_id is not None:check(plan_id==token,'batch plan mismatch')
        with n.scratch(n.directory(rev),h['files']) as job:
            results=bundle(job,ids,changes)
            changes_out=[]
            for target,item in zip(spec.targets,results,strict=True):
                data=item['data']
                diff=er.audit(data['before'],data['after'],target.edit)
                check(data['changed']==bool(diff) and data['after']['report']==target.report,'unexpected change')
                changes_out.append(dict(report=target.report,name=data['before']['name'],changes=diff))
            changed=sum(bool(x['changes']) for x in changes_out)
            saved=False
            if changed:
                fresh=bundle(job,ids)
                check(all(a['data']['after']==b['data'] for a,b in zip(results,fresh,strict=True)),'batch reopen mismatch')
                if plan_id is not None:
                    n.publish(job,h['rows'],rev)
                    saved=True
            return dict(revision=job if saved else rev,parent_revision=rev,changed=changed,saved=saved,
                        reports=changes_out,plan_id=token,verified=True,bindings_unchanged=True)

def compare_data(a,b,offset,limit):
    check(0<=offset<=100000 and 1<=limit<=150,'comparison pagination')
    changes=[]
    def walk(x,y,path):
        if x==y:return
        if isinstance(x,dict) and isinstance(y,dict):
            for k in sorted(x.keys()|y.keys()):walk(x.get(k),y.get(k),path+[k])
        elif isinstance(x,list) and isinstance(y,list):
            for field in ('name','key'):
                if not all(isinstance(i,dict) and i.get(field) for i in x+y):continue
                left,right=({i[field]:i for i in items} for items in (x,y))
                if len(left)!=len(x) or len(right)!=len(y):continue
                if set(left)==set(right) and list(left)!=list(right):
                    changes.append(dict(path=path+['order'],before=list(left),after=list(right)))
                walk(left,right,path)
                return
            for i in range(max(len(x),len(y))):
                walk(x[i] if i<len(x) else None,y[i] if i<len(y) else None,path+[i])
        else:changes.append(dict(path=path,before=x,after=y))
    walk(a,b,[])
    return dict(left=a['report'],right=b['report'],compatible=er.schema(a)==er.schema(b),total=len(changes),
                sections=dict(Counter(c['path'][0] for c in changes)),changes=changes[offset:offset+limit],more=offset+limit<len(changes))

def compare(rev,left,right,parent,offset,limit):
    with store.editor_lock():
        h=active(rev)
        if parent:
            check(h['parent'],'no parent revision')
            other=receipt(h['parent'])[0]
            check(info(other)['project_guid']==info(h)['project_guid'],'different project')
            with n.scratch(n.directory(other['revision']),other['files']) as job:
                a=bundle(job,[left])[0]['data']
            with n.scratch(n.directory(rev),h['files']) as job:
                b=bundle(job,[right])[0]['data']
        else:
            with n.scratch(n.directory(rev),h['files']) as job:
                a,b=[i['data'] for i in bundle(job,[left,right])]
        return dict(revision=rev,left_revision=h['parent'] if parent else rev,**compare_data(a,b,offset,limit))

def propose(rows,find,replace,match_case):
    check(1<=len(find)<=100 and len(replace)<=120 and find.strip() and find!=replace,'distinct literal text required')
    check(all(c.isprintable() and c not in '{}<>\\' for c in find+replace),'plain text only')
    pattern=re.compile(re.escape(find),0 if match_case else re.IGNORECASE)
    targets=[];skipped=[];preview=[]
    for entry in rows:
        data=entry['data']
        captions={}
        for cell in data['components']:
            value=cell.get('text')
            if not value or not pattern.search(value):continue
            if not cell['editable']:
                skipped.append(dict(report=entry['id'],cell=cell['name']))
                continue
            change=pattern.sub(lambda _:replace,value)
            if change==value:continue
            check(cell['name'] not in captions,'duplicate text component')
            captions[cell['name']]=change
            preview.append(dict(report=entry['id'],cell=cell['name'],before=value,after=change))
            check(len(preview)<=240,'too many replacements, narrow selection')
        if captions:
            edit=er.Patch(schema_id=er.schema(data),captions=captions)
            er.validate(edit)
            targets.append(Target(report=entry['id'],edit=edit))
    return dict(batch=Batch(targets=targets).model_dump() if targets else None,preview=preview,
                protected_count=len(skipped),protected=skipped[:100])

def replace_text(rev,ids,find,replace,match_case):
    unique(ids,24)
    with store.editor_lock():
        h=active(rev)
        with n.scratch(n.directory(rev),h['files']) as job:
            return dict(revision=rev,**propose(bundle(job,ids),find,replace,match_case))
