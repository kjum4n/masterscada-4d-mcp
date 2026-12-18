"""Typed changes to existing reports inside pinned editor copies only."""
from copy import deepcopy
from datetime import datetime
from typing import Literal,Annotated
from pydantic import Field,StrictInt
import json,re,math,operator,os
if __package__:from . import matrix as m
else:import matrix as m
store,n,p,check=m.store,m.n,m.p,m.check
Name=Annotated[str,Field(min_length=1,max_length=150)]
Num=Annotated[float,Field(ge=-1e12,le=1e12,allow_inf_nan=False)]
Stamp=Annotated[str,Field(pattern=r'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}$')]
OPS=dict(EqualTo=operator.eq,NotEqualTo=operator.ne,GreaterThan=operator.gt,GreaterThanOrEqualTo=operator.ge,
         LessThan=operator.lt,LessThanOrEqualTo=operator.le)

class Clause(p.Strict):
    column:Name
    op:Literal['EqualTo','NotEqualTo','GreaterThan','GreaterThanOrEqualTo','LessThan','LessThanOrEqualTo']
    value:Num
    parameter:str|None=Field(default=None,pattern=r'^Mcp[A-Za-z][A-Za-z0-9_]{0,43}$',description='Optional prompted Double parameter. Omit for a constant.')

class Band(p.Strict):
    band:Name
    filters:list[Clause]=Field(max_length=8,description='Replace the numeric AND conditions. Empty list clears the selection.')

class Archive(p.Strict):
    source:Name
    start:Stamp|None=None
    end:Stamp|None=None
    interval:StrictInt|None=Field(default=None,ge=1,le=86400,description='Count in the existing source resampling unit')
    reset:bool=False

class Patch(p.Strict):
    schema_id:str=Field(pattern='^[0-9a-f]{64}$')
    captions:dict[Name,str]=Field(default_factory=dict,max_length=80)
    archives:list[Archive]=Field(default_factory=list,max_length=12)
    bands:list[Band]=Field(default_factory=list,max_length=12)
    parameters:dict[Name,Num]=Field(default_factory=dict,max_length=32)

def validate(edit):
    check(edit.captions or edit.archives or edit.bands or edit.parameters,'empty template')
    for value in edit.captions.values():
        check(1<=len(value)<=160 and value==value.strip() and not value.startswith(('=','+','-','@'))
              and all(c.isprintable() and c not in '{}<>\\' for c in value),'literal captions required')
    check(len({a.source for a in edit.archives})==len(edit.archives),'duplicate archive')
    for a in edit.archives:
        if a.reset:check(not any([a.start,a.end,a.interval]),'reset takes no values')
        else:
            check(bool(a.start)==bool(a.end) and (a.start or a.interval),'provide both dates or interval')
            if a.start:
                try:start,end=map(datetime.fromisoformat,[a.start,a.end])
                except ValueError as e:raise p.ToolError('Invalid report date') from e
                check(1970<=start.year<=end.year<=2099 and start<end,'invalid report period')
    check(len({b.band for b in edit.bands})==len(edit.bands),'duplicate band')
    names={k.casefold() for k in edit.parameters}
    for band in edit.bands:
        for f in band.filters:
            check(re.fullmatch(r'[^\W\d]\w*',f.column),'use a single source column name')
            if f.parameter:
                check(f.parameter.casefold() not in names,'duplicate parameter assignment')
                names.add(f.parameter.casefold())
    return edit.model_dump(exclude={'schema_id'})

def schema(s):
    return m.signature([s['pages'],sorted((c['name'],c['kind'],c['parent'] or '',c['editable']) for c in s['components']),
        sorted((d['name'],d['kind'],[(c['name'],c['type'],c['kind']) for c in d['columns']]) for d in s['sources']),
        sorted((b['name'],b['source']) for b in s['bands'])])

def pick(items,key):
    found=[i for i in items if i['name']==key]
    check(len(found)==1,'missing or ambiguous selector '+key[:80])
    return found[0]

def number(s):
    try:x=float(s)
    except (ValueError,TypeError) as e:raise p.ToolError('unsupported numeric literal') from e
    check(math.isfinite(x),'finite numbers required')
    return x

def conditions(s,band):
    b=pick(s['bands'],band)
    check(not b['filters'] or (b['enabled'] and b['mode']=='And'),'disabled or non-AND band')
    result=[]
    for f in b['filters']:
        prefix=b['source']+'.'
        if f['item']=='Expression':
            # Parse only the precise grammar emitted by Predicate. No code evaluation.
            symbols=dict(zip(('==','!=','>','>=','<','<='),OPS))
            for part in f['expression'].split(' && '):
                match=re.fullmatch(r'\('+re.escape(prefix)+r'([^\W\d]\w*) (==|!=|>=|<=|>|<) (Mcp[A-Za-z][A-Za-z0-9_]{0,43}|-?[0-9]+(?:\.[0-9]+)?(?:E[+-]?[0-9]+)?)\)',part)
                check(match,'custom filter expression')
                column,op,rhs=match.groups()
                param=rhs if rhs.startswith('Mcp') else None
                if param:
                    v=pick(s['variables'],param)
                    check(v['editable'] and v['prompt'],'custom filter parameter')
                result.append(Clause(column=column,op=symbols[op],value=number(v['value'] if param else rhs),parameter=param))
            continue
        check(f['item']=='Value' and f['column'].startswith(prefix) and f['op'] in OPS and not f['expression']
              and f['type'] in ('Expression','Numeric'),'unsupported filter')
        param=f['value'] if f['type']=='Expression' else None
        if param:
            v=pick(s['variables'],param)
            check(v['editable'] and v['prompt'] and re.fullmatch('Mcp[A-Za-z][A-Za-z0-9_]{0,43}',param),'custom filter expression')
        result.append(Clause(column=f['column'][len(prefix):],op=f['op'],value=number(v['value'] if param else f['value']),parameter=param))
    return result

def literal(expr):
    if not expr:return None
    match=re.fullmatch(r'new DateTime\(([0-9]+(?:, [0-9]+){5})\)',expr)
    check(match,'dynamic date expressions are protected')
    return datetime(*map(int,match[1].split(', '))).isoformat()

def source_settings(s,key):
    ds=pick(s['sources'],key)
    check(ds['kind']=='MsArchiveSource','select archive')
    fields={i['key']:i['expression'] for i in ds['parameters']}
    span=fields.get('resampleInterval')
    check(not span or re.fullmatch('[0-9]{1,5}',span),'dynamic interval is protected')
    start,end=(literal(fields.get(i)) for i in ('startTime','endTime'))
    return Archive(source=key,start=start,end=end,interval=int(span) if span else None,reset=not (span or start or end))

def extract(s,captions,archives,bands,parameters):
    texts={}
    for key in captions:
        cell=pick(s['components'],key)
        check(cell['editable'],'calculated text cannot be transferred')
        texts[key]=cell['text']
    values={}
    for key in parameters:
        v=pick(s['variables'],key)
        check(v['editable'],'read-only parameter')
        values[key]=number(v['value'])
    edit=Patch(schema_id=schema(s),captions=texts,archives=[source_settings(s,k) for k in archives],
               bands=[Band(band=k,filters=conditions(s,k)) for k in bands],parameters=values)
    validate(edit)
    return edit.model_dump(exclude_none=True)

def audit(before,after,edit):
    check(schema(before)==schema(after)==edit.schema_id,'incompatible report template')
    # Remove only the explicitly selected fields from comparison. All links, expressions,
    # component geometry and unselected settings must remain identical.
    expected=deepcopy(before)
    diff=[]
    def put(a,b,k,label):
        if a[k]!=b[k]:
            diff.append(dict(field=label,before=a[k],after=b[k]))
            a[k]=b[k]
    for k,text in edit.captions.items():
        a,b=pick(expected['components'],k),pick(after['components'],k)
        check(a['editable'] and b['text']==text,'caption mismatch')
        put(a,b,'text',k)
    for arc in edit.archives:
        a,b=pick(expected['sources'],arc.source),pick(after['sources'],arc.source)
        old=source_settings(before,arc.source)
        curr=source_settings(after,arc.source)
        if arc.reset:check(curr.reset,'reset mismatch')
        else:
            check((curr.start,curr.end,curr.interval)==(arc.start or old.start,arc.end or old.end,arc.interval or old.interval),'archive parameters mismatch')
        for i,j in zip(a['parameters'],b['parameters'],strict=True):
            if i['key'] in ('startTime','endTime','resampleInterval'):put(i,j,'expression',arc.source+'.'+i['key'])
    values=dict(edit.parameters)
    for band in edit.bands:
        a=pick(expected['bands'],band.band)
        b=pick(after['bands'],band.band)
        conditions(before,band.band)
        check(conditions(after,band.band)==band.filters,'filter mismatch')
        for k in ('filters','mode','enabled'):put(a,b,k,band.band+'.'+k)
        for f in band.filters:
            if f.parameter:values[f.parameter]=f.value
    for k,val in values.items():
        v=pick(after['variables'],k)
        check(v['editable'] and number(v['value'])==val,'variable mismatch')
        if any(x['name']==k for x in before['variables']):
            put(pick(expected['variables'],k),v,'value',k)
        else:
            check(k not in edit.parameters and v['prompt'],'unexpected variable')
            expected['variables'].append(v)
            diff.append(dict(field=k,before=None,after=v['value']))
    check(expected==after,'unrequested changes detected')
    return diff

def operation(mode,revision,report,edit=None,plan_id=None):
    check(0<report<2**63,'invalid report ID')
    changes=validate(edit) if edit else None
    with store.editor_lock():
        h=n.head()
        check(h['revision']==revision,'stale native revision')
        token=m.signature([store.VERSION,'existing-report',revision,h['files'],report,edit.model_dump() if edit else None])
        if mode=='apply':check(token==plan_id,'report plan mismatch')
        with n.scratch(n.directory(revision),h['files']) as job:
            def run(patch=None):
                return store.invoke(job,'native',dict(job=job,existing=dict(report=report,changes=patch)))
            if mode=='read':
                data=run()
                return dict(revision=revision,schema_id=schema(data),**data)
            check(mode in ('plan','apply') and changes,'edit required')
            result=run(changes)
            diff=audit(result['before'],result['after'],edit)
            check(bool(diff)==result['changed'],'change status mismatch')
            saved=False
            if diff:
                check(run()==result['after'],'editor reopen mismatch')
                if mode=='apply':
                    n.publish(job,h['rows'],revision)
                    saved=True
            return dict(revision=job if saved else revision,report=report,plan_id=token,changes=diff,
                        saved=saved,verified=True,schema_id=edit.schema_id,bindings_unchanged=True)

def filter_test(revision,report,band):
    check(os.getenv('MS4D_TRUSTED_TEST_HOST')=='1','Runtime disabled')
    s=operation('read',revision,report)
    clauses=conditions(s,band)
    check(1<=len(clauses)<=8 and len({c.column for c in clauses})==1,'bench needs a filtered single numeric column')
    ds=pick(s['sources'],pick(s['bands'],band)['source'])
    col=pick(ds['columns'],clauses[0].column)
    check(col['numeric'] and col['link'],'linked numeric column required')
    opts=source_settings(s,ds['name'])
    check(opts.start and opts.end,'bench needs literal report dates')
    spec=dict(name='FilterTrial',title='Проверка фильтра',unit='',kind='day',start=opts.start,end=opts.end,metric='sum')
    filters=[dict(c.model_dump(),column='Reading') for c in clauses]
    evidence=p.run_fixture(revision,dict(source=col['link']),[spec],filters)
    history=evidence['history']
    def read(db):
        rows=db.execute('select value from data_raw where archive_itemid=? and layer=0 and status_code=0 order by source_time limit 1001',(history['archive_id'],)).fetchall()
        samples=[v for v, in rows]
        check(len(samples)==history['count'] and math.fsum(samples)==history['sum'],'archive mismatch')
        expected=[x for x in samples if all(OPS[c.op](x,c.value) for c in clauses)]
        rendered=store.invoke('0'*32,'check_filters',dict(filters=filters,samples=samples))
        check(rendered['values']==expected and rendered['total']==math.fsum(expected),'Stimulsoft filter or total mismatch')
        return dict(rows=len(samples),matched=len(expected),total=rendered['total'],first=expected[:1],last=expected[-1:])
    with store.editor_lock():
        proof=p.archive_read(p.archive_file(evidence['archive']),read)
        check(proof['archive_sha256']==evidence['archive'],'archive changed')
    return dict(evidence,report=report,band=band,conditions=[c.model_dump() for c in clauses],selection=proof,
                scope='Examples fixture, selected dates and one-column filters. Post-stop Stimulsoft rendering of synthetic raw values. No source scripts or client printing.')
