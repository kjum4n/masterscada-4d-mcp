"""Local native project history, report sets and reversible edits."""
from collections import Counter
from xml.etree import ElementTree as ET
from typing import Annotated,Literal
from pydantic import Field,StrictInt,StrictFloat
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

class Selection(p.Strict):
    captions:list[er.Name]=Field(default_factory=list,max_length=80)
    archives:list[er.Name]=Field(default_factory=list,max_length=12)
    bands:list[er.Name]=Field(default_factory=list,max_length=12)
    parameters:list[er.Name]=Field(default_factory=list,max_length=32)

def report_set(rev,ids,snapshots):
    unique(ids,25)
    check(re.fullmatch('[a-f0-9]{32}',rev),'invalid revision')
    if snapshots is None:
        with store.editor_lock():
            h=active(rev)
            with n.scratch(n.directory(rev),h['files']) as job:
                return [x['data'] for x in bundle(job,ids)]
    check(len(snapshots)==len(ids) and len(json.dumps(snapshots,allow_nan=False))<=2000000,'snapshot size')
    selected={v['report']:v for v in snapshots}
    check(set(selected)==set(ids) and all(type(k)==int for k in selected),'snapshot IDs')
    for v in snapshots:
        check(v['revision']==rev and er.schema(v)==v['schema_id'],'snapshot revision or schema changed')
    return [selected[k] for k in ids]

# Bounded syntax recognition only. No expression evaluation or calls to the report engine.
_COLUMN=r'[^\W\d]\w*\.[^\W\d]\w*'
_TERM=re.compile(r'(?P<agg>Sum|Avg|Min|Max|Count)\(\s*(?P<field>'+_COLUMN+r')\s*\)|(?P<direct>'+_COLUMN+r')|[0-9]+(?:\.[0-9]+)?|[()+*/-]')
def expression_inputs(expr):
    if not expr or len(expr)>4096:return None
    terms=[]
    expect=True
    depth=pos=count=0
    operator=False
    while pos<len(expr):
        if expr[pos].isspace():
            pos+=1
            continue
        match=_TERM.match(expr,pos)
        if not match or count>=256:return None
        pos=match.end()
        count+=1
        token=match.group()
        if token=='(':
            if not expect or depth>=24:return None
            depth+=1
        elif token==')':
            if expect or not depth:return None
            depth-=1
        elif token in ('+','-','*','/'):
            if expect and token not in ('+','-'):return None
            if expr[pos:pos+1]==token:return None
            operator=expect=True
        else:
            if not expect:return None
            if match['field'] or match['direct']:terms.append((match['field'] or match['direct'],match['agg']))
            expect=False
    if depth or expect or not terms:return None
    return terms,operator

def references(s,signal=None,offset=0,limit=200,columns=None):
    fields={}
    issues=[]
    refs=[]
    total=matched=0
    def include(item):
        nonlocal total,matched
        total+=1
        if signal is not None and item['signal']!=signal:return
        if columns is not None and item['column'] not in columns:return
        if offset<=matched<offset+limit:refs.append(item)
        matched+=1
    unparsed=[]
    for source in s['sources']:
        for col in source['columns']:
            k=source['name']+'.'+col['name']
            if k in fields:issues.append(dict(code='duplicate_column',column=k))
            fields[k]=col
            if col['kind'] in ('MsArchiveBindedColumn','MsVariableColumn'):
                if type(col.get('link'))!=int or col['link']<=0:
                    issues.append(dict(code='unbound_column',column=k))
    for comp in s['components']:
        text=comp.get('text') or ''
        if not text or comp.get('editable'):continue
        check(type(text)==str and len(text)<=65536,'invalid formula text')
        matches=list(re.finditer(r'\{([^{}]*)\}',text))
        if text.count('{')!=len(matches) or text.count('}')!=len(matches):
            unparsed.append(comp['name'])
            continue
        if not matches and '.' in text:unparsed.append(comp['name'])
        for match in matches:
            parsed=expression_inputs(match.group(1).strip())
            if parsed is None:
                unparsed.append(comp['name'])
                continue
            dependencies,arithmetic=parsed
            for expr,agg in dependencies:
                col=fields.get(expr)
                if col is None:
                    issues.append(dict(code='unresolved_reference',component=comp['name'],column=expr[:300]))
                    continue
                item=dict(component=comp['name'],column=expr,signal=col.get('link'))
                if arithmetic:item['arithmetic']=True
                if agg:item['aggregate']=agg
                if agg!='Count' and (agg or arithmetic):
                    if col['kind']=='MsArchiveBindedColumn' and col.get('numeric') is False:
                        issues.append(dict(code='non_numeric_aggregate' if agg else 'non_numeric_operand',
                                           component=comp['name'],column=expr[:300]))
                    elif col['kind']!='MsArchiveBindedColumn' or col.get('numeric') is not True:
                        unparsed.append(comp['name'])
                include(item)
    for band in s['bands']:
        source=band['source']
        if not source:continue
        if not any(d['name']==source for d in s['sources']):
            issues.append(dict(code='missing_band_source',band=band['name']))
        try:conditions=er.conditions(s,band['name'])
        except (p.ToolError,ValueError):
            unparsed.append(band['name'])
            continue
        for cond in conditions:
            name=source+'.'+cond.column
            if name not in fields:issues.append(dict(code='missing_filter_column',band=band['name'],column=name))
            else:include(dict(band=band['name'],column=name,signal=fields[name].get('link')))
    return dict(report=s['report'],issues=issues[:100],issue_count=len(issues),
                uses=refs,use_count=matched,total_uses=total,offset=offset,next_offset=offset+limit if offset+limit<matched else None,
                unchecked=sorted(set(unparsed))[:80],
                unchecked_count=len(set(unparsed)),truncated=len(issues)>100 or matched>len(refs) or len(set(unparsed))>80)

def reference_check(rev,report,snapshot,signal=None,offset=0,limit=200):
    if signal is not None:unique([signal])
    check(0<=offset<=2000000 and 1<=limit<=200,'invalid reference page')
    doc=report_set(rev,[report],None if snapshot is None else [snapshot])[0]
    return dict(revision=rev,origin='editor' if snapshot is None else 'snapshot',
                scope='Direct columns, arithmetic, single-column Sum, Avg, Min, Max and Count, supported numeric band filters. Issues cover the entire report.',**references(doc,signal,offset,limit))

def transfer(rev,source,targets,selection,snapshots):
    unique(targets,24)
    picks=selection.model_dump()
    check(any(picks.values()) and all(len(set(v))==len(v) for v in picks.values()),'select distinct settings')
    src,*dest=report_set(rev,[source,*targets],snapshots)
    check(not references(src)['issue_count'],'source has unresolved bindings')
    edit=er.extract(src,**picks)
    template=er.Patch.model_validate(edit)
    proposed=[]
    rows=[]
    blocked=False
    for doc in dest:
        rid=doc['report']
        status=dict(report=rid,changes=[])
        rows.append(status)
        if er.schema(doc)!=edit['schema_id']:
            status['state']='incompatible'
            blocked=True
            continue
        audit=references(doc)
        status['unchecked']=audit['unchecked_count']
        if audit['issue_count']:
            status['state']='broken_bindings'
            blocked=True
            continue
        try:
            before=er.extract(doc,**picks)
            for b in template.bands:
                for c in b.filters:
                    if c.parameter:
                        existing=[v for v in doc['variables'] if v['name'].casefold()==c.parameter.casefold()]
                        check(not existing or (len(existing)==1 and existing[0]['name']==c.parameter
                              and existing[0]['editable'] and existing[0]['prompt']),'protected parameter')
        except (p.ToolError,ValueError):
            status['state']='protected'
            blocked=True
            continue
        for field,names in picks.items():
            for i,name in enumerate(names):
                key=i if field in ('bands','archives') else name
                old,new=before[field][key],edit[field][key]
                if field=='archives' and not new.get('reset'):new={**old,**new}
                if old!=new:status['changes'].append(dict(section=field,name=name,before=old,after=new))
        status['state']='ready' if status['changes'] else 'unchanged'
        if status['changes']:proposed.append(Target(report=rid,edit=template))
    check(sum(len(x['changes']) for x in rows)<=240,'preview too large')
    batch=Batch(targets=proposed).model_dump(exclude_none=True) if proposed and not blocked else None
    return dict(revision=rev,source=source,origin='editor' if snapshots is None else 'snapshot',
                targets=rows,blocked=blocked,batch=batch,next_step='native_report_batch_plan' if batch else None)

class ColumnBinding(p.Strict):
    source:er.Name
    column:er.Name
    signal:Id

class FlowSetting(p.Strict):
    column:Id
    signal:Id
    current_method:Literal['Trapezium','LeftRectangle']
    current_divisor:StrictFloat=Field(ge=0,le=1e9,allow_inf_nan=False)
    method:Literal['linear','step']
    per:Literal['hour','minute','second']

def predict_flow(before,settings):
    from copy import deepcopy
    check(before.get('truncated') is False,'need complete report source list')
    expected=deepcopy(before)
    changes=[]
    commands=[]
    for choice in settings:
        selected=[r for r in expected['signals'] if r['column']==choice.column]
        check(len(selected)==1 and selected[0].get('id')==choice.signal,'flow column or signal mismatch')
        current=selected[0].get('settings') or {}
        check(current.get('mode')=='Periodic' and current.get('aggregate')=='Integral','expected a periodic integral')
        check(current.get('integration_method')==choice.current_method and current.get('divisor')==choice.current_divisor,
              'flow settings changed')
        method='Trapezium' if choice.method=='linear' else 'LeftRectangle'
        divisor=dict(hour=3600,minute=60,second=1)[choice.per]
        command=dict(column=choice.column,signal=choice.signal,current_method=choice.current_method,
                     current_divisor=choice.current_divisor,method=method,divisor=divisor)
        commands.append(command)
        if method!=choice.current_method or divisor!=choice.current_divisor:
            changes.append(command)
            current.update(integration_method=method,divisor=divisor)
    return expected,commands,changes

def flow_edit(rev,report,settings,plan_id=None):
    unique([report])
    check(1<=len(settings)<=24,'select 1..24 flow columns')
    unique([s.column for s in settings])
    with store.editor_lock():
        head=active(rev)
        token=m.signature([store.VERSION,'flow-settings',rev,head['files'],report,[s.model_dump() for s in settings]])
        if plan_id is not None:check(token==plan_id,'flow plan mismatch')
        with n.scratch(n.directory(rev),head['files']) as job:
            def inspect():
                return store.invoke(job,'native',dict(job=job,period=dict(report=report,verify=True)))
            before=inspect()
            expected,commands,changes=predict_flow(before,settings)
            template=bundle(job,[report])[0]['data']
            result=store.invoke(job,'native',dict(job=job,flow_edit=dict(report=report,settings=commands)))
            check(result['changed']==len(changes),'unexpected flow change count')
            check(inspect()==expected,'archive settings differ after reopen')
            check(bundle(job,[report])[0]['data']==template,'report template or bindings changed')
            saved=plan_id is not None and bool(changes)
            if saved:n.publish(job,head['rows'],rev)
            return dict(revision=job if saved else rev,parent_revision=rev,report=report,plan_id=token,
                        changes=changes,verified=True,saved=saved,
                        scope='Stored periodic integral settings only. Review unit captions and dependent calculations separately.')

class ColumnMove(ColumnBinding):
    current_signal:Id

def binding_check(doc,expected):
    check(1<=len(expected)<=64 and len({(x.source,x.column) for x in expected})==len(expected),
          'select 1..64 distinct archive columns')
    results=[]
    for x in expected:
        matches=[c for source in doc['sources'] if source['name']==x.source for c in source['columns'] if c['name']==x.column]
        actual=matches[0]['link'] if len(matches)==1 else None
        state=('missing' if not matches else 'ambiguous' if len(matches)>1 else
               'unsupported' if matches[0]['kind']!='MsArchiveBindedColumn' else 'unbound' if not actual else
               'wrong_signal' if actual!=x.signal else 'match')
        results.append(dict(source=x.source,column=x.column,expected=x.signal,actual=actual,state=state))
    return dict(report=doc['report'],checked=results,passed=all(r['state']=='match' for r in results))

def report_bindings(rev,report,expected):
    doc=report_set(rev,[report],None)[0]
    return dict(revision=rev,**binding_check(doc,expected))

def predicted_columns(doc,moves,mode='permutation'):
    from copy import deepcopy
    check(1<=len(moves)<=24,'select 1..24 archive columns')
    check(mode in ('permutation','direct_provider'),'invalid column mode')
    check(mode=='direct_provider' or Counter((x.source,x.current_signal) for x in moves)==Counter((x.source,x.signal) for x in moves),
          'expected permutation within each source')
    old=[ColumnBinding(source=x.source,column=x.column,signal=x.current_signal) for x in moves]
    check(binding_check(doc,old)['passed'],'unexpected column provider')
    after=deepcopy(doc)
    for x in moves:
        src=er.pick(after['sources'],x.source)
        column=er.pick(src['columns'],x.column)
        check(column['numeric'],'only numeric archive columns')
        column['link']=x.signal
    return after

def rewire_report(rev,report,moves,plan_id=None,mode='permutation'):
    unique([report])
    check(1<=len(moves)<=24,'select 1..24 archive columns')
    with store.editor_lock():
        head=active(rev)
        req=dict(report=report,moves=[x.model_dump() for x in moves],direct_provider=mode=='direct_provider')
        token=m.signature([store.VERSION,'report-columns',rev,head['files'],req])
        if plan_id is not None:check(plan_id==token,'column plan mismatch')
        with n.scratch(n.directory(rev),head['files']) as job:
            before=bundle(job,[report])[0]['data']
            expected=predicted_columns(before,moves,mode)
            updated={x.source+'.'+x.column:x.signal for x in moves if x.signal!=x.current_signal}
            audit=references(before,columns=set(updated))
            check(not audit['issue_count'],'report contains unresolved references')
            impact=dict(affected_count=audit['use_count'],uses=[dict(x,new_signal=updated[x['column']]) for x in audit['uses'] if x['column'] in updated],
                        unchecked=audit['unchecked'],unchecked_count=audit['unchecked_count'],truncated=audit['truncated'])
            details=store.invoke(job,'native',dict(job=job,report_wires=req))
            check(Counter((x['source'],x['column'],x['signal']) for x in details)==
                  Counter((x.source,x.column,x.signal) for x in moves),'column edit mismatch')
            changed=sum(x.signal!=x.current_signal for x in moves)
            after=bundle(job,[report])[0]['data']
            check(after==expected,'report reopen mismatch')
            saved=plan_id is not None and bool(changed)
            if saved:n.publish(job,head['rows'],rev)
            return dict(revision=job if saved else rev,parent_revision=rev,report=report,plan_id=token,changes=req['moves'],
                        mode=mode,impact=impact,editor_columns=details,changed_count=changed,saved=saved,verified=True,
                        scope='Numeric source links only. Confirm units, scale and archived samples independently.')

def filter_ranges(clauses,overrides):
    check(len(clauses)<=8,'at most eight numeric conditions')
    names={c.parameter for c in clauses if c.parameter}
    check(set(overrides)<=names and all(type(v) in (int,float) and -1e12<=v<=1e12 for v in overrides.values()),
          'unknown filter parameter or invalid value')
    result=[]
    for column in sorted({c.column for c in clauses}):
        lower=upper=None
        omit=set()
        indexes=[]
        for index,c in enumerate(clauses):
            if c.column!=column:continue
            indexes.append(index)
            v=overrides.get(c.parameter,c.value)
            if c.op in ('EqualTo','GreaterThan','GreaterThanOrEqualTo'):
                limit=(v,c.op=='GreaterThan')
                lower=max(lower,limit) if lower else limit
            if c.op in ('EqualTo','LessThan','LessThanOrEqualTo'):
                limit=(v,c.op=='LessThan')
                if not upper or v<upper[0] or (v==upper[0] and limit[1]):upper=limit
            if c.op=='NotEqualTo':omit.add(v)
        reason=None
        if lower and upper:
            if lower[0]>upper[0]:reason='reversed_bounds'
            elif lower[0]==upper[0]:
                if lower[1] or upper[1]:reason='open_single_point'
                elif lower[0] in omit:reason='excluded_single_point'
        def bound(pair):
            return dict(value=pair[0],inclusive=not pair[1]) if pair else None
        result.append(dict(column=column,conditions=indexes,lower=bound(lower),upper=bound(upper),
                           excluded=sorted(omit),contradiction=reason))
    return result

def filter_review(rev,report,band,snapshot,overrides,samples):
    check(1<=len(band)<=150 and len(samples)<=256,'invalid band or more than 256 sample rows')
    doc=report_set(rev,[report],None if snapshot is None else [snapshot])[0]
    source=er.pick(doc['bands'],band)['source']
    ds=er.pick(doc['sources'],source)
    clauses=er.conditions(doc,band)
    check(clauses,'select a filtered numeric band')
    original=filter_ranges(clauses,{})
    effective=filter_ranges(clauses,overrides)
    columns={c.column for c in clauses}
    for col in columns:
        check(er.pick(ds['columns'],col).get('numeric') is True,'select numeric columns')
    tally=[0]*len(clauses)
    accepted=missing=0
    for row in samples:
        check(set(row)<=columns and all(v is None or type(v) in (int,float) and -1e100<=v<=1e100
                                         for v in row.values()),'unexpected column or sample type')
        if any(row.get(k) is None for k in columns):
            missing+=1
            continue
        failures=[j for j,c in enumerate(clauses)
                  if not er.OPS[c.op](row[c.column],overrides.get(c.parameter,c.value))]
        if not failures:accepted+=1
        for j in failures:tally[j]+=1
    runtime=None
    if len(columns)==1:
        col=er.pick(ds['columns'],clauses[0].column)
        if col['kind']=='MsArchiveBindedColumn' and type(col.get('link'))==int and col['link']>0:
            runtime=dict(signal=col['link'],conditions=[dict(op=c.op,value=overrides.get(c.parameter,c.value)) for c in clauses])
    return dict(runtime_arguments=runtime,revision=rev,report=report,band=band,source=source,origin='snapshot' if snapshot else 'editor',
                defaults=original,ranges=effective,default_contradiction=any(r['contradiction'] for r in original),
                contradiction=any(r['contradiction'] for r in effective),
                clauses=[dict(c.model_dump(),effective=overrides.get(c.parameter,c.value),failed_rows=tally[j])
                         for j,c in enumerate(clauses)],
                samples=dict(total=len(samples),matched=accepted,missing=missing,rejected=len(samples)-accepted-missing),
                scope='Supported numeric AND filters only. Real-number bounds, no archive read or script evaluation. Counts concern supplied complete rows.')
