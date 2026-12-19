"""Dry run for pens. A caller-provided snapshot is never an authorization to write."""
from collections import Counter
from typing import Annotated,Literal
from pydantic import BaseModel,ConfigDict,Field,StrictInt,StrictFloat,StrictBool
if __package__:from . import native_design as d
else:import native_design as d

Value=StrictInt|StrictFloat|StrictBool|str
Fields=Annotated[dict[str,Value],Field(min_length=1,max_length=20)]
Id=d.w.Id

class Row(BaseModel):
    model_config=ConfigDict(extra='ignore',strict=True)
    id:Id
    kind:Literal['pen']
    scope:Literal['project','library','system']
    path:list[Id]=Field(min_length=4,max_length=60)
    values:Fields
    editable:list[str]=Field(max_length=20)
    locked:list[str]=Field(max_length=20)

class Snapshot(d.p.Strict):
    revision:str=Field(pattern='^[a-f0-9]{32}$')
    trend:Id
    items:list[Row]=Field(max_length=48)

class Patch(d.p.Strict):
    id:Id
    fields:Fields
    expected:Fields|None=None

def same(x,y):
    # bool is an int subclass in Python but not an interchangeable editor value.
    return (type(x)==bool)==(type(y)==bool) and x==y

def preview(rev,trend,edits,snapshot=None):
    d.w.unique([trend])
    d.w.unique([x.id for x in edits],48)
    supplied=snapshot is not None
    if snapshot is None:snapshot=Snapshot.model_validate(d.pens(rev,trend))
    d.check(snapshot.revision==rev and snapshot.trend==trend,'snapshot revision or trend mismatch')
    rows={x.id:x for x in snapshot.items}
    d.check(len(rows)==len(snapshot.items) and all(x.path[0]==x.id and x.path[3]==trend for x in snapshot.items)
            and len({tuple(x.path[1:3]) for x in snapshot.items})<=1,'ambiguous pen paths')
    errors=[]
    changes=[]
    selected=[]
    sources=[]
    targets=[]
    approvals=set()
    warnings=[]
    visible={i:r.values.get('visible') for i,r in rows.items()}
    for patch in edits:
        row=rows.get(patch.id)
        def issue(code,key=None):errors.append(dict(id=patch.id,field=key,code=code))
        if not row:
            issue('not_in_trend')
            continue
        old=row.values
        for key,v in (patch.expected or {}).items():
            if key not in old or not same(old[key],v):issue('unexpected_before',key)
        fields={}
        for key,v in patch.fields.items():
            if key not in d.RULES['pen'] or key not in old:
                issue('unsupported',key)
                continue
            if key in row.locked or key not in row.editable:
                issue('locked',key)
                continue
            try:
                one=d.Edit(id=row.id,kind='pen',fields={key:v})
                normalized=d.validate(d.Batch(items=[one],allow_rebind=True))['items'][0]['fields'][key]
            except (ValueError,d.p.ToolError):
                issue('invalid_value',key)
                continue
            if not same(old[key],normalized):fields[key]=normalized
        if not fields:continue
        after={**old,**fields}
        if {'min_y','max_y','autoscale'} & fields.keys():
            low,high=after.get('min_y'),after.get('max_y')
            if type(low) not in (int,float) or type(high) not in (int,float) or not low<high:
                issue('invalid_range','min_y')
            if after.get('autoscale') and {'min_y','max_y'} & fields.keys():
                warnings.append(dict(id=patch.id,code='automatic_scale_enabled'))
        if 'source_id' in fields:
            source=old['source_id']
            if type(source)!=int or source<=0:issue('missing_source','source_id')
            sources.append(source)
            targets.append(fields['source_id'])
            approvals.add('allow_rebind')
        if row.scope=='library':approvals.add('allow_library')
        visible[row.id]=after.get('visible')
        selected.append(d.Edit(id=row.id,kind='pen',fields=fields))
        changes.extend(dict(id=row.id,field=k,before=old[k],after=v) for k,v in fields.items())
    if Counter(sources)!=Counter(targets):
        errors.append(dict(id=None,field='source_id',code='not_a_permutation'))
    if visible and all(v is False for v in visible.values()):
        warnings.append(dict(id=None,code='all_pens_hidden'))
    batch=d.Batch(items=selected).model_dump() if selected and not errors else None
    return dict(revision=rev,trend=trend,source='snapshot' if supplied else 'editor',valid=not errors,
        errors=errors,warnings=warnings,changes=[] if errors else changes,
        confirmations=sorted(approvals) if batch else [],batch=batch,
        next_step='Check confirmations and use native_design_plan on the current revision.' if batch else None)


class Resize(d.p.Strict):
    action:Literal['append','remove']
    trend:Id
    source:Id
    pen:Id|None=None

def verify_size(change,result,reopened):
    before=result['before']
    after=result['after']
    d.check(after==reopened,'pen list changed on reopen')
    for group in (before,after):
        d.check(1<=len(group)<=48 and len({r['id'] for r in group})==len(group),'invalid pen list')
        d.check(all(r['kind']=='pen' and r['scope']=='project' and len(r['path'])>=4
                    and r['path'][3]==change.trend for r in group),'pen outside project trend')
    first,last=(before,after) if change.action=='append' else (after,before)
    d.check(first==last[:-1],'adjacent pen or link changed')
    target=last[-1]
    d.check(target['id']==result['id'] and target['after'].get('source_id')==change.source,'unexpected affected pen')
    if change.action=='remove':d.check(target['id']==change.pen,'unexpected removal')
    else:d.check(all(r['after'].get('source_id')!=change.source for r in first),'duplicate pen source')
    return target

def resize(rev,change,plan_id=None):
    d.check((change.pen is not None)==(change.action=='remove'),'specify the final pen ID for removal only')
    with d.store.editor_lock():
        h=d.w.active(rev)
        request=change.model_dump()
        token=d.m.signature([d.store.VERSION,'pen_size',rev,h['files'],request])
        if plan_id is not None:d.check(plan_id==token,'pen plan mismatch')
        with d.n.scratch(d.n.directory(rev),h['files']) as job:
            def invoke(**payload):return d.store.invoke(job,'native',dict(job=job,**payload))
            result=invoke(pen_change=request)
            rows=invoke(design=dict(items=[],trend_id=change.trend))
            target=verify_size(change,result,rows)
            save=plan_id is not None
            if save:
                summary=d.summarize([dict(kind='pen',field=change.action,id=target['id'])])
                d.n.publish(job,h['rows'],rev,design_summary=summary)
            return dict(revision=job if save else rev,parent_revision=rev,saved=save,plan_id=token,
                        trend=change.trend,action=change.action,source=change.source,
                        affected=d.detail([target])[0],before_count=len(result['before']),after_count=len(rows),
                        preserved=min(len(result['before']),len(rows)),verified=True,
                        note='A newly allocated ID is provisional until apply. Undo with native_restore_plan and native_restore_apply.')
