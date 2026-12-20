"""Project-local aggregate types, templates and exact instance overrides."""
from typing import Literal
from pydantic import Field,StrictInt
from math import prod
from collections import defaultdict,deque
from copy import deepcopy
if __package__:from . import logic_runtime as rt
else:import logic_runtime as rt
if __package__:from . import equipment as eq
else:import equipment as eq
n=rt.n
st=n.st
check=n.check
ScalarType=str
class Axis(st.Model):
    start:StrictInt=Field(ge=0,le=32700)
    length:StrictInt=Field(ge=1,le=64)
class Member(st.Model):
    name:str=Field(min_length=1,max_length=40)
    type:ScalarType
class Shape(st.Model):
    name:str=Field(min_length=1,max_length=40)
    kind:Literal['STRUCT','ARRAY']
    fields:list[Member]|None=Field(None,min_length=1,max_length=24)
    axes:list[Axis]|None=Field(None,min_length=1,max_length=3)
    element:ScalarType|None=None
class Parameter(st.Model):
    name:str=Field(min_length=1,max_length=40)
    type:str=Field(min_length=1,max_length=40)
    value:st.Scalar|None=None
class Override(st.Model):
    instance:StrictInt=Field(gt=0,lt=2**63)
    parameter:StrictInt=Field(gt=0,lt=2**63)
    expected:str=Field(min_length=1,max_length=48)
    value:st.Scalar
class Extension(st.Model):
    id:StrictInt=Field(gt=0,lt=2**63)
    fields:list[Member]=Field(default_factory=list,max_length=12)
    length:StrictInt|None=Field(None,ge=2,le=64)
class Batch(st.Model):
    existing_owner_id:StrictInt|None=Field(None,gt=0,lt=2**63,description='Append only to this local object ID. Also provide its exact owner name and an existing template_id.')
    equipment:list[eq.Device]=Field(default_factory=list,max_length=16)
    screen:eq.Panel|None=None
    extensions:list[Extension]=Field(default_factory=list,max_length=8)
    shapes:list[Shape]=Field(default_factory=list,max_length=8)
    name:str|None=Field(None,min_length=1,max_length=40)
    parameters:list[Parameter]=Field(default_factory=list,max_length=32)
    owner:str|None=Field(None,min_length=1,max_length=40)
    instances:list[str]=Field(default_factory=list,max_length=16)
    changes:list[Override]=Field(default_factory=list,max_length=64)

def unique(names,other=()):
    used={v.casefold() for v in other}
    for x in names:
        check(st.identifier(x).casefold() not in used,'duplicate or reserved name')
        used.add(x.casefold())

def validate_shape(s):
    if s.kind=='STRUCT':
        check(s.fields and not s.element and not s.axes,'STRUCT requires fields only')
        unique([f.name for f in s.fields],[s.name])
    else:
        check(s.element and s.axes and not s.fields and prod(x.length for x in s.axes)<=64,'ARRAY needs element, 1..3 axes, maximum 64 cells')

def scalar(t,s):
    if t=='BOOL':
        check(s in ('True','False'),'Boolean readback')
        return s=='True'
    if t in ('INT','DINT'):return st.number(t,int(s))
    if t=='REAL':return st.number(t,float(s.replace(',','.')))
    check(False,'expected a supported scalar')

def prepare(data,b):
    check(not data['truncated'],'too many instances for complete readback')
    check(b.name or b.shapes or b.changes or b.instances or b.extensions or b.equipment,'empty batch')
    unique([s.name for s in b.shapes],data['reserved'])
    for s in b.shapes:validate_shape(s)
    raw=b.model_dump()
    eq.devices(raw,data)
    raw['shapes']=eq.evaluate(deepcopy(data['types']),raw['shapes'],raw['extensions'])
    selected=data['template']
    if b.existing_owner_id:
        check(selected and raw['instances'] and not (b.name or b.changes or b.shapes or b.extensions),
              'append only to an existing owner using a selected template')
    else:raw.pop('existing_owner_id')
    if b.name:
        check(not selected and b.parameters,'new template requires template_id=0 and parameters')
        unique([b.name],[x['name'] for x in data['catalog']])
        unique([p.name for p in b.parameters],[b.name])
        types={s.name for s in b.shapes}|{t['name'] for t in data['types']}
        for p,q in zip(b.parameters,raw['parameters']):
            if p.type in ('BOOL','INT','DINT','REAL'):
                q['value']=str(st.number(p.type,p.value))
            else:check(p.type in types and p.value is None,'use a project aggregate without scalar initial value')
    else:check(not b.parameters,'parameters require new template')
    if raw['instances']:
        check((selected or b.name) and b.owner and (b.existing_owner_id or len(raw['instances'])+len(data['instances'])<=128),'provide owner and template, maximum 128 visible instances')
        unique([b.owner,*raw['instances']])
    else:check(not b.owner,'unused owner')
    entries={i['id']:i for i in data['instances']}
    touched=set();impact=[]
    for patch,q in zip(b.changes,raw['changes']):
        item=entries.get(patch.instance)
        check(item and item['local'],'unknown or inherited instance')
        p=next((v for v in item['parameters'] if v['id']==patch.parameter),None)
        check(p and p['id'] not in touched and not p['sources'] and p['shape'] is None,'unknown, repeated, linked or non-scalar parameter')
        touched.add(p['id'])
        check(p['value']==patch.expected,'stale expected value')
        v=st.number(p['type'],patch.value)
        check(v!=scalar(p['type'],patch.expected),'unchanged override')
        q['value']=str(v)
        impact.append(dict(instance=item['id'],parameter=p['id'],name=p['name'],before=p['value'],after=q['value'],direct_consumers=p['consumers']))
    return raw,impact

def appended(before,raw):
    """Resolve a full replay only. A mixed request must never duplicate an existing item."""
    parent=raw.get('existing_owner_id')
    if not parent:return []
    siblings=[x for x in before['instances'] if x['parent']==parent]
    lookup={x['name'].casefold():x for x in siblings}
    check(len(lookup)==len(siblings),'ambiguous existing names')
    check(all(x['owner']==raw['owner'] and x['local'] for x in siblings),'existing owner name mismatch')
    found=[lookup.get(k.casefold()) for k in raw['instances']]
    if not any(found):return []
    check(all(found),'mixed existing and new names, submit only missing equipment')
    for i,row in enumerate(found):
        check(row['name']==raw['instances'][i],'instance name case conflict')
        actual={p['name']:p for p in row['parameters']}
        values={v['name']:v for v in raw['presets'][i]} if raw.get('presets') else {}
        for base in before['template']['parameters']:
            p=actual.get(base['name'])
            check(p and p['type']==base['type'] and p['shape']==base['shape'],'existing instance shape mismatch')
            if base['type'] in eq.BASIC:
                expected=values.get(base['name'],base)['value']
                check(not p['sources'] and expected is not None and p['value'] is not None and
                      scalar(p['type'],p['value'])==scalar(base['type'],expected),'different or linked existing setting')
            else:check(False,'existing aggregate instance requires manual comparison')
        check(len(actual)==len(before['template']['parameters']),'extra instance fields')
    return found

def plain(d):return {k:v for k,v in d.items() if k!='id'}
def verify(before,raw,answer,after):
    check(not after['truncated'],'truncated verification')
    newtypes=answer['types'];created=answer['created']
    check(len(newtypes)==len(set(newtypes))==len(raw['shapes']) and len(created)==len(set(created))==len(raw['instances']),'new identities')
    expected_types=deepcopy(before['types'])
    eq.evaluate(expected_types,raw['shapes'],raw['extensions'])
    for t in expected_types:
        if t['kind']!='STRUCT':continue
        got=next((v for v in after['types'] if v['id']==t['id']),None)
        check(got and len(got['fields'])==len(t['fields']),'missing extended type')
        for field,v in zip(t['fields'],got['fields']):
            if 'id' not in field:field['id']=v['id']
    check([v for v in after['types'] if v['id'] not in newtypes]==expected_types,'prior type layout or ID changed')
    check(sorted(after['reserved'])==sorted(before['reserved']+[x['name'] for x in raw['shapes']]),'type list')
    for k,s in zip(newtypes,raw['shapes']):
        got=next((v for v in after['types'] if v['id']==k),None)
        check(got,'missing new type')
        value=plain(got)
        for key in ['fields','axes']:
            if value[key]:value[key]=[plain(x) for x in value[key]]
        check(value==s,'type layout changed')
    id=answer['template']
    existing=deepcopy(before['catalog'])
    if raw['name']:
        check(id and all(x['id']!=id for x in existing),'template ID reused')
        meta=next((x for x in after['catalog'] if x['id']==id),None)
        check(meta and meta['name']==raw['name'] and meta['fields']==len(raw['parameters']) and meta['uses']==len(created),'template metadata')
        existing.append(meta)
    else:
        check(id==(before['template'] or {}).get('id',0) and before['template']==after['template'],'template changed')
        for t in existing:
            if t['id']==id:t['uses']+=len(created)
    check(sorted(existing,key=lambda t:t['id'])==after['catalog'],'unexpected reference counts')
    old=deepcopy(before['instances'])
    changed={v['parameter']:v for v in raw['changes']}
    current={i['id']:i for i in after['instances']}
    for i in old:
        check(i['id'] in current,'missing instance')
        seen={p['id']:p for p in current[i['id']]['parameters']}
        for p in i['parameters']:
            change=changed.get(p['id'])
            if change:
                check(p['id'] in seen and scalar(p['type'],change['value'])==scalar(p['type'],seen[p['id']]['value']),'wrong persisted value')
                p['value']=seen[p['id']]['value']
        check(i==current[i['id']],'unexpected instance or link change')
    check(len(current)==len(old)+len(created) and not set(created)&{i['id'] for i in old},'instance set changed')
    if id:
        template=after['template']
        check(template and template['id']==id,'template mismatch')
        if raw['name']:
            keys={v['name']:v['id'] for v in after['types']}
            params={p['name']:p for p in template['parameters']}
            for p in raw['parameters']:
                a=params.get(p['name'])
                check(a and not a['sources'],'missing attribute')
                if p['value'] is None:check(a['shape']==keys[p['type']],'lost type binding')
                else:check(a['type']==p['type'] and scalar(p['type'],a['value'])==scalar(p['type'],p['value']),'default value')
        def interface(i):return sorted((p['name'],p['type'],p['shape'],p['value']) for p in i['parameters'])
        for j,(k,name) in enumerate(zip(created,raw['instances'])):
            row=current.get(k)
            expected=deepcopy(template)
            if raw.get('presets'):
                for preset in raw['presets'][j]:
                    p=next(p for p in expected['parameters'] if p['name']==preset['name'])
                    check(row,'missing instance')
                    v=next((p2['value'] for p2 in row['parameters'] if p2['name']==p['name']),None)
                    check(v is not None and scalar(p['type'],v)==scalar(p['type'],preset['value']),'wrong preset')
                    p['value']=v
            if raw.get('existing_owner_id'):check(row and row['parent']==raw['existing_owner_id'],'wrong instance parent')
            check(row and row['local'] and row['name']==name and row.get('owner')==raw['owner'] and interface(row)==interface(expected),'wrong instance')
    return dict(preserved_instances=len(old),verified_changes=len(changed),**answer)

def dependencies(d,seeds,depth):
    forward=defaultdict(set);back=defaultdict(set)
    for e in d['edges']:
        forward[e['source']].add(e['target']);back[e['target']].add(e['source'])
    def walk(graph):
        paths={x:[x] for x in seeds};q=deque(seeds)
        while q:
            u=q.popleft()
            for v in sorted(graph[u]):
                if v not in paths and len(paths[u])<=depth:
                    paths[v]=paths[u]+[v];q.append(v)
        return [dict(id=k,path=v) for k,v in paths.items() if k not in seeds]
    return dict(d,requires=walk(forward),affected=walk(back),depth=depth,
                scope='Bounded editor links and interface members. No script or text search. External nodes are leaves.')

class DefaultEdit(st.Model):
    parameter:StrictInt=Field(gt=0,lt=2**63)
    expected:str=Field(min_length=1,max_length=48)
    value:st.Scalar

def default_edits(data,settings):
    check(not data['truncated'] and data.get('template') and all(i['local'] for i in data['instances']),
          'select a complete local template with direct project instances')
    check(1<=len(settings)<=16 and len({x.parameter for x in settings})==len(settings)
          and len(settings)*len(data['instances'])<=512,'select distinct parameters for at most 512 instance checks')
    params=data['template']['parameters']
    edits=[]
    for x in settings:
        rows=[v for v in params if v['id']==x.parameter]
        check(len(rows)==1,'unknown template parameter')
        item=rows[0]
        check(not item['sources'] and item['type'] in eq.BASIC and item['shape'] is None
              and item['value']==x.expected,'linked, unsupported or changed template parameter')
        check(sum(v['name']==item['name'] for v in params)==1,'ambiguous template attribute')
        target=st.number(item['type'],x.value)
        for obj in data['instances']:
            selected=[v for v in obj['parameters'] if v['name']==item['name']]
            check(len(selected)==1 and selected[0]['type']==item['type'] and selected[0]['shape'] is None and
                  not selected[0]['sources'] and selected[0]['value'] is not None,'linked or unsupported instance parameter')
        if scalar(item['type'],x.expected)!=target:
            edits.append(dict(parameter=x.parameter,expected=x.expected,value=str(target)))
    return edits

def default_effects(before,after,edits):
    # Compare the entire exposed snapshot, permitting only proven default propagation.
    predicted=deepcopy(before)
    impacts=[]
    for edit in edits:
        key=edit['parameter']
        prev=next(x for x in predicted['template']['parameters'] if x['id']==key)
        new=next((x for x in after['template']['parameters'] if x['id']==key),None)
        typ=prev['type']
        old_value=scalar(typ,prev['value'])
        new_value=scalar(typ,edit['value'])
        check(new and new['value'] is not None and scalar(typ,new['value'])==new_value,'default not persisted')
        prev['value']=new['value']
        for obj,fresh in zip(predicted['instances'],after['instances'],strict=True):
            original=next(v for v in obj['parameters'] if v['name']==prev['name'])
            observed=next((v for v in fresh['parameters'] if v['id']==original['id']),None)
            check(observed and observed['value'] is not None,'lost instance field')
            v=scalar(typ,original['value'])
            y=scalar(typ,observed['value'])
            check(v==y or (v==old_value and y==new_value),'unexpected instance change or lost override')
            state='propagated' if v!=y else 'different_value_preserved' if v!=old_value else 'unchanged'
            impacts.append(dict(instance=obj['id'],parameter=original['id'],template_parameter=key,
                                before=original['value'],after=observed['value'],status=state,
                                consumer_count=len(original['consumers'])))
            original['value']=observed['value']
    check(predicted==after,'unexpected structure, link or instance changes')
    return impacts

def change_defaults(revision,template,settings,plan_id=None):
    check(0<template<2**63,'select a local template ID')
    with n.store.editor_lock():
        h=n.head()
        check(h['revision']==revision,'stale revision')
        with n.scratch(n.directory(revision),h['files']) as job:
            def invoke(**kw):return n.store.invoke(job,'native',dict(job=job,assets=dict(template=template,**kw)))
            before=invoke()
            check((before.get('template') or {}).get('id')==template,'template mismatch')
            edits=default_edits(before,settings)
            if edits:
                check(invoke(defaults=edits).get('changed')==len(edits),'default edit mismatch')
                after=invoke()
            else:after=before
            impacts=default_effects(before,after,edits)
            digest=st.digest([n.store.VERSION,'defaults',revision,h['files'],template,[s.model_dump() for s in settings],before,after])
            saved=plan_id is not None and bool(edits)
            if plan_id is not None:check(plan_id==digest,'default plan mismatch')
            if saved:n.publish(job,h['rows'],revision)
            return dict(revision=job if saved else revision,parent=revision,template=template,plan_id=digest,
                        saved=saved,verified=True,changes=edits,instances=len(before['instances']),effects=impacts,
                        scope='Observed direct instance values after reopening the copy. An unchanged value alone does not prove an explicit override.')

class ExpectedLink(st.Model):
    instance:StrictInt=Field(gt=0,lt=2**63)
    parameter:StrictInt=Field(gt=0,lt=2**63)
    source:StrictInt|None=Field(gt=0,lt=2**63)

def validate_links(expected):
    check(1<=len(expected)<=32 and len({(x.instance,x.parameter) for x in expected})==len(expected),
          'select 1..32 distinct instance and parameter pairs')

def link_review(data,expected):
    from collections import Counter
    validate_links(expected)
    check(data.get('template') and not data['truncated'],'select a complete template')
    items={x['id']:x for x in data['instances']}
    fields={x['id']:x for x in data['template']['parameters']}
    check(len(items)==len(data['instances']) and len(fields)==len(data['template']['parameters']),'ambiguous IDs')
    rows=[]
    targets=set()
    consumers=defaultdict(list)
    desired=Counter(x.source for x in expected if x.source is not None)
    for x in expected:
        instance=items.get(x.instance)
        origin=fields.get(x.parameter)
        check(instance and instance['local'] and origin,'unknown local instance or template field')
        matches=[f for f in instance['parameters'] if f['name']==origin['name']]
        check(len(matches)==1 and sum(f['name']==origin['name'] for f in fields.values())==1,'ambiguous field')
        f=matches[0]
        check(f['type']==origin['type'] and f['type'] in eq.BASIC and f.get('shape') is None,'expected matching scalar types')
        key=f['id']
        check(key not in targets and key!=x.source,'duplicate or self reference')
        targets.add(key)
        actual=f['sources']
        check(all(type(i) is int and i>0 for i in actual),'unexpected source metadata')
        for i in set(actual):consumers[i].append(key)
        if len(actual)>1:state='ambiguous'
        elif not actual:state='missing' if x.source is not None else 'matched'
        elif x.source is None:state='unexpected'
        elif actual[0]!=x.source:state='mismatch'
        else:state='matched'
        rows.append(dict(instance=x.instance,parameter=x.parameter,target=key,field_name=f['name'],
                         instance_name=instance['name'],type=f['type'],expected=x.source,actual=actual,state=state))
    shared=[dict(source=i,targets=links,expected=all(r['expected']==i for r in rows if r['target'] in links))
            for i,links in sorted(consumers.items()) if len(links)>1]
    crossed=[]
    for i,a in enumerate(rows):
        for b in rows[i+1:]:
            if (a['state']==b['state']=='mismatch' and a['actual']==[b['expected']] and b['actual']==[a['expected']]
                and all(desired[k]==len(consumers[k])==1 for k in (a['expected'],b['expected']))):
                crossed.append([a['target'],b['target']])
    counts=Counter(r['state'] for r in rows)
    return dict(revision=data['revision'],template=data['template']['id'],passed=counts['matched']==len(rows),
                counts=dict(counts),checks=rows,shared_sources=shared,crossed_pairs=crossed,
                scope='Only selected local ReadValue inputs. Compares IDs, not physical signal meaning. No link changes or provider substitution.')

def transfer_settings(data,parameters,targets,source=None,replace_distinct=False):
    check(data.get('template') and not data['truncated'],'select a complete template')
    check(1<=len(parameters)<=16 and len(set(parameters))==len(parameters) and
          1<=len(targets)<=64 and len(set(targets))==len(targets) and len(parameters)*len(targets)<=64,
          'select distinct template parameters and targets, at most 64 cells')
    check(source not in targets,'source is also a target')
    template=data['template']
    instances={x['id']:x for x in data['instances']}
    check(len(instances)==len(data['instances']) and all(i in instances and instances[i]['local']
          for i in targets+([] if source is None else [source])),'select local direct instances')
    origin=template if source is None else instances[source]
    def field(obj,base):
        matched=[v for v in obj['parameters'] if v['name']==base['name']]
        check(len(matched)==1,'missing or ambiguous parameter')
        v=matched[0]
        check(v['type']==base['type'] and v['type'] in eq.BASIC and not v['sources']
              and v['shape'] is None and v['value'] is not None,'need unlinked scalar settings')
        return v,scalar(v['type'],v['value'])
    rows=[]
    changes=[]
    conflicts=0
    for key in parameters:
        bases=[x for x in template['parameters'] if x['id']==key]
        check(len(bases)==1,'select template parameter IDs')
        base,initial=field(template,bases[0])
        donor,value=field(origin,base)
        for i in targets:
            current,old=field(instances[i],base)
            distinct=old!=initial
            status='same' if old==value else 'protected' if distinct and not replace_distinct else 'change'
            if status=='protected':conflicts+=1
            if status=='change':
                changes.append(Override(instance=i,parameter=current['id'],expected=current['value'],value=value))
            rows.append(dict(instance=i,template_parameter=key,parameter=current['id'],source_parameter=donor['id'],
                        before=current['value'],proposed=donor['value'],default=base['value'],status=status,
                        differs_from_default=distinct,consumer_count=len(current['consumers'])))
    batch=None
    if changes and not conflicts:
        proposal=Batch(changes=changes)
        prepare(data,proposal)
        batch=proposal.model_dump(include={'changes'})
    return dict(revision=data.get('revision'),template_id=template['id'],source=source,rows=rows,
                protected=conflicts,valid=not conflicts,batch=batch,
                scope='Compare effective scalar values. A value matching the default does not prove inheritance. Applying writes explicit instance values, without resetting inheritance.')

def instance_preview(revision,template,parameters,targets,source,replace_distinct):
    check(0<template<2**63 and all(0<i<2**63 for i in parameters+targets+([] if source is None else [source])),
          'select positive IDs')
    data=execute('read',revision,template)
    return transfer_settings(data,parameters,targets,source,replace_distinct)

def panel_layout(data,query):
    steps,rows=eq.project_panel(data,query)
    parents={x['parent'] for x in rows}
    check(len(parents)==1 and len({x['name'].casefold() for x in rows})==len(rows),'select unique instances under one station')
    for row in rows:
        fields={p['name']:p for p in row['parameters']}
        check(fields.get(query.screen.status,{}).get('type')=='BOOL' and
              fields.get(query.screen.value,{}).get('type') in eq.BASIC-{'BOOL'},'need BOOL status and numeric value')
    return steps,rows,parents.pop()

def panel_change(revision,template,query,plan_id=None):
    check(0<template<2**63,'select a template')
    with n.store.editor_lock():
        h=n.head()
        check(h['revision']==revision,'stale revision')
        with n.scratch(n.directory(revision),h['files']) as job:
            def invoke(**args):return n.store.invoke(job,'native',dict(job=job,assets=args))
            before=invoke(template=template)
            steps,rows,owner=panel_layout(before,query)
            key=st.digest([n.store.VERSION,'equipment panel',revision,h['files'],template,query.model_dump(),before,steps])
            if plan_id is not None:check(key==plan_id,'panel plan mismatch')
            result=invoke(panel=steps,panel_owner_id=owner)
            created=result['created']
            check(type(created)==bool,'invalid status')
            panel=invoke(panel=steps)
            eq.verify_panel(panel,steps,rows)
            check(panel['screen']['owner_id']==owner and invoke(template=template)==before,'owner, instance or link drift')
            saved=created and plan_id is not None
            if saved:n.publish(job,h['rows'],revision)
            return dict(revision=job if saved else revision,parent=revision,template=template,owner_id=owner,
                        plan_id=key,status=('created' if saved else 'create') if created else 'unchanged',
                        verified=True,saved=saved,instances=query.instance_ids,name=query.screen.name,
                        screen_id=panel['screen']['id'] if saved or not created else None,
                        bindings=len(panel['bindings']['bindings']),elements=len(panel['screen']['elements']),
                        svg=eq.svg(steps,rows))

def execute(mode,revision,template=0,batch=None,plan=None,seeds=None,depth=2,probe=None):
    check(0<=template<2**63,'template ID')
    if mode=='deps':check(seeds and len(set(seeds))==len(seeds)<=32 and all(0<x<2**63 for x in seeds) and 1<=depth<=6,'1..32 seed IDs and depth 1..6')
    if mode in ('test','panel_test'):check(n.os.environ.get('MS4D_TRUSTED_TEST_HOST')=='1','Runtime disabled')
    try:
        with n.store.editor_lock():
            h=n.head()
            check(h['revision']==revision,'stale revision')
            with n.scratch(n.directory(revision),h['files']) as job:
                def invoke(**kw):return n.store.invoke(job,'native',dict(job=job,assets=kw))
                if mode=='deps':return dict(revision=revision,**dependencies(invoke(seeds=seeds,depth=depth),seeds,depth))
                before=invoke(template=template)
                if mode in ('panel_read','panel_test'):
                    layout,rows=eq.project_panel(before,probe)
                    actual=invoke(panel=layout)
                    eq.verify_panel(actual,layout,rows)
                    result=dict(revision=revision,verified=True,panel=actual)
                    if mode=='panel_read':return dict(result,svg=eq.svg(layout,rows),source='editor initial values, generated preview')
                    req,judge=eq.fixture(rows,probe)
                    return dict(result,runtime=rt.run(req,judge,52,'Reconstructed read-only panel, initial values and source pins in Examples'))
                if mode=='read':return dict(revision=revision,**before)
                if mode=='test':return dict(revision=revision,runtime=test(before,probe))
                raw,impact=prepare(before,batch)
                seeds=[x['id'] for x in raw['extensions']]
                def links():
                    g=invoke(seeds=seeds,depth=6)
                    check(not g['limited'],'too many references for complete comparison')
                    return g
                prior=links() if seeds else None
                digest=st.digest([n.store.VERSION,revision,h['files'],before,raw,prior])
                if mode=='plan' and not batch.existing_owner_id:
                    return dict(revision=revision,saved=False,plan_id=digest,template=template,batch=raw,impact=impact,dependencies=dependencies(prior,seeds,6) if prior else None)
                check(mode=='plan' or (mode=='apply' and digest==plan),'plan mismatch')
                if batch.existing_owner_id:
                    found=appended(before,raw)
                    if found:
                        if raw.get('panel'):eq.verify_panel(invoke(panel=raw['panel']),raw['panel'],found)
                        return dict(revision=revision,saved=False,plan_id=digest,status='unchanged',verified=True,
                                    existing=[i['id'] for i in found],existing_owner_id=batch.existing_owner_id)
                    check(len(raw['instances'])+len(before['instances'])<=128,'maximum 128 visible instances')
                answer=invoke(template=template,batch=raw)
                after=invoke(template=answer['template'])
                audit=verify(before,raw,answer,after)
                if prior:
                    fresh=links()
                    check(all(v in fresh['edges'] for v in prior['edges']),'lost existing type or signal links')
                    audit['preserved_edges']=len(prior['edges'])
                panel=None
                if raw.get('panel'):
                    panel=invoke(panel=raw['panel'])
                    eq.verify_panel(panel,raw['panel'],[i for i in after['instances'] if i['id'] in answer['created']])
                if mode=='plan':
                    return dict(revision=revision,saved=False,plan_id=digest,status='append',verified=True,template=template,
                                batch=raw,existing_owner_id=batch.existing_owner_id,names=raw['instances'],
                                preserved_instances=audit['preserved_instances'],new_screen=batch.screen.name if panel else None)
                n.publish(job,h['rows'],revision)
                return dict(revision=job,parent=revision,plan_id=digest,saved=True,reopened=True,audit=audit,panel=panel,**after)
    except (ValueError,TypeError,KeyError) as exc:raise n.ToolError('Library validation: '+str(exc).splitlines()[0][:180]) from exc

class Replay(st.Model):
    struct_id:StrictInt=Field(gt=0)
    array_id:StrictInt=Field(gt=0)
    field:str=Field(min_length=1,max_length=80)
    parameter:str=Field(min_length=1,max_length=80)
    instance_ids:list[StrictInt]=Field(min_length=1,max_length=8)

def recipe(before,probe):
    from itertools import product
    check(before['template'] and not before['truncated'] and len(set(probe.instance_ids))==len(probe.instance_ids),'select one complete template and distinct instances')
    def shape(key,kind):
        item=next((t for t in before['types'] if t['id']==key and t['kind']==kind),None)
        check(item,'select a local '+kind)
        return item
    record=shape(probe.struct_id,'STRUCT')
    array=shape(probe.array_id,'ARRAY')
    lookup={t['name']:t for t in before['types']}
    path=probe.field.split('.')
    check(1<=len(path)<=5 and all(path),'expected nested field path')
    components=[]
    target=record
    for key in path:
        check(target and target['kind']=='STRUCT','not a STRUCT')
        selected=next((i for i,f in enumerate(target['fields']) if f['name']==key),None)
        check(selected is not None,'field not found')
        components.append('Field'+str(selected))
        kind=target['fields'][selected]['type']
        target=lookup.get(kind)
    f='.'.join(components)
    check(kind in eq.BASIC and array['element'] in (kind,record['name']),'field and array type mismatch')
    suffix='.'+f if array['element']==record['name'] else ''
    def parameter(x):
        p=next((p for p in x['parameters'] if p['name']==probe.parameter),None)
        check(p and not p['sources'] and p['value'] is not None and p['type']==kind,'unlinked scalar of matching type required')
        return str(scalar(p['type'],p['value']))
    default=parameter(before['template'])
    defs=[];aliases={};visiting=set()
    def declare(t):
        name=t['name']
        if name in aliases:return aliases[name]
        check(name not in visiting and len(visiting)<6 and t['kind']=='STRUCT','invalid nested structure')
        visiting.add(name)
        members=[]
        for j,x in enumerate(t['fields']):
            typ=x['type']
            check(typ in eq.BASIC or typ in lookup,'unsupported field')
            members.append(Member(name='Field'+str(j),type=typ if typ in eq.BASIC else declare(lookup[typ])))
        visiting.remove(name)
        alias='BenchRecord' if t is record else 'Nested'+str(len(defs))
        aliases[name]=alias
        defs.append(Shape(name=alias,kind='STRUCT',fields=members))
        return alias
    root_type=declare(record)
    defs.append(Shape(name='BenchBuffer',kind='ARRAY',element=root_type if suffix else kind,axes=[Axis(**plain(a)) for a in array['axes']]))
    for s in defs:validate_shape(s)
    eq.evaluate([], [s.model_dump() for s in defs],[])
    axes=defs[-1].axes
    cells=list(product(*(range(a.start,a.start+a.length) for a in axes)))
    check(len(probe.instance_ids)<=len(cells),'not enough distinct array cells')
    if len(cells)>1:cells.insert(1,cells.pop())
    attrs=[dict(name='ScanNo',type='INT',value='0')]
    pins=[dict(name='ScanNo',type='INT',direction='output',initial='0')]
    code=['ScanNo := ScanNo + 1;']
    feeds=[];samples=[];mapping=[]
    initial='False' if kind=='BOOL' else '0'
    for i,k in enumerate(probe.instance_ids):
        obj=next((v for v in before['instances'] if v['id']==k),None)
        check(obj and obj['local'],'unknown local instance')
        value=parameter(obj)
        key='Slot'+str(i)
        src='InputVal'+str(i)
        samples.append(dict(name=key,type=kind,value=value))
        pins.append(dict(name=src,direction='input',type=kind,initial=initial))
        feeds.append(dict(input=src,instance=key,output='Setting'))
        cell=','.join(map(str,cells[i]))
        code.extend([f'RecordData.{f} := {src};',f'BufferData[{cell}]{suffix} := RecordData.{f};'])
        for prefix,expr in [('RecordOut','RecordData.'+f),('ArrayOut',f'BufferData[{cell}]{suffix}')]:
            tag=prefix+str(i)
            attrs.append(dict(name=tag,type=kind,value=initial))
            pins.append(dict(name=tag,type=kind,direction='output',initial=initial))
            mapping.append(dict(signal=tag,instance=k,indices=list(cells[i]),expected=scalar(kind,value)))
            # Read array cells after all writes so aliasing is observable.
            if prefix=='RecordOut':code.append(tag+' := '+expr+';')
    for i in range(len(samples)):
        code.append('ArrayOut'+str(i)+' := BufferData['+','.join(map(str,cells[i]))+']'+suffix+';')
    for name,t in [('RecordData',defs[-2]),('BufferData',defs[-1])]:
        pins.append(dict(name=name,direction='local',initial=None,type=t.name))
    unit=dict(name='TypeProbe',variables=pins,blocks=[],definitions=[],body='\n'.join(code),feeds=feeds)
    steps=[dict(op='isolate_example'),dict(op='object',name='DataBench',parent=[],parameters=attrs),
           dict(op='shapes',shapes=[s.model_dump() for s in defs]),
           dict(op='sample_objects',samples=samples,parameters=[dict(name='Setting',type=kind,value=default)]),
           dict(op='structured',parent=['DataBench'],unit=unit)]
    def judge(rows):
        scans={r['ScanNo']:r for r in rows if type(r.get('ScanNo')) is int}
        checks=[]
        for scan in (30,40,50):
            for x in mapping:
                v=scans.get(scan,{}).get(x['signal'])
                ok=type(v) is type(x['expected']) and v==x['expected']
                if kind=='REAL' and type(v) in (float,int):ok=st.math.isclose(x['expected'],v,rel_tol=1e-6,abs_tol=1e-7)
                checks.append(dict(x,scan=scan,actual=v,passed=ok))
        return dict(passed=all(c['passed'] for c in checks),passed_count=sum(c['passed'] for c in checks),checks=checks,
                    storage=kind,selected_field=probe.field,instance_count=len(samples))
    return dict(steps=steps),judge

def test(data,probe):
    req,judge=recipe(data,probe)
    return rt.run(req,judge,52,'Projected library parameter, instance values and native STRUCT/ARRAY layouts under synthetic names in Examples')
