"""Transactional project-library, ST and interprogram operations."""
if __package__:from . import logic_model as m,logic_runtime
else:import logic_model as m,logic_runtime
n=m.n
check=n.check

def apply_model(before,edits):
    check(1<=len(edits)<=24,'1..24 edits required')
    for key in {e.target for e in edits}:
        group=[e for e in edits if e.target==key]
        check(len(group)==1 or (all(e.op=='edit_token' for e in group) and len({e.token for e in group})==len(group)),
              'use distinct targets or distinct tokens of the same FB')
    expected=m.deepcopy(before)
    units,pins,decl=m.index(expected)
    blocks={b['id']:b for b in expected['blocks']}
    names={x['name'].casefold() for x in blocks.values()}
    changes=[];raw=[];copies=[]
    def callers(k,seen=None):
        seen=set() if seen is None else seen
        if k in seen:return
        seen.add(k)
        refs=blocks[k]
        check(refs['uses']==len(refs['instances']),'truncated caller list')
        for r in refs['instances']:
            check(r['id'] in decl and decl[r['id']][0]['id']==r['unit'] and units[r['unit']]['editable'] and
                  units[r['unit']]['kind'] in ('ProgramST','FunctionBlockST'),'include all declared callers before editing shared FB')
            if r['unit'] in blocks:callers(r['unit'],seen)
    for e in edits:
        args=e.model_dump(exclude_none=True)
        op=e.op
        required={'nest_block':{'name','source','body'},'edit_token':{'token','expected','body'},'copy_block':{'name'},'edit_body':{'body'},'use_block':{'source'},'connect':{'source'},'disconnect':set()}
        check(set(args)==required[op]|{'op','target'},'missing or unexpected argument for '+op)
        if op in ('nest_block','edit_token'):
            x=units.get(e.target)
            check(x and x['editable'] and e.target in blocks and not any(p['providers'] for p in x['pins']),'local unlinked ST block required')
            callers(e.target)
            if op=='edit_token':
                args['token']=m.existing.patch(x,units,e.token,e.expected,e.body)
                changes.append(dict(op=op,target=e.target,token=e.token,previous=e.expected,replacement=e.body,
                                    line=x['body'].count('\n',0,args['token'])+1,affected=blocks[e.target]['instances']))
            else:
                check(e.source in units and e.source in blocks and e.source!=e.target and units[e.source]['editable'] and
                      not x['instances'] and not x.get('locals'),'select a separate nested type and an empty declaration list')
                m.definition(x,units)
                refs=blocks[e.source]
                check(refs['uses']==len(refs['instances'])<128,'truncated references')
                inst=dict(id=-e.target,name=m.st.identifier(e.name),type=units[e.source]['name'],template=e.source,custom=True)
                x['instances'].append(inst)
                decl[inst['id']]=(x,inst)
                refs['uses']+=1
                refs['instances'].append(dict(id=inst['id'],unit=x['id']))
                prev=x['body'];x['body']=e.body
                args['body']=x['body']=m.definition(x,units)
                changes.append(dict(**args,previous=prev))
        elif op in ('copy_block','edit_body'):
            x=units.get(e.target)
            check(x and x['editable'] and x['id'] in blocks,'select a local ST function block')
            m.definition(x,units)
            if op=='copy_block':
                check(not x['instances'],'copy only standalone scalar definitions')
                m.st.identifier(e.name)
                check(e.name.casefold() not in names,'duplicate library name')
                names.add(e.name.casefold())
                clone=m.deepcopy(x)
                clone['name']=e.name
                clone['body']=m.definition(clone)
                args['body']=clone['body'];copies.append(clone)
                changes.append(dict(op=op,target=e.target,name=e.name,interface=m.shape(x)))
            else:
                refs=blocks[e.target]
                callers(e.target)
                old=x['body'];x['body']=e.body
                args['body']=x['body']=m.definition(x,units)
                check(old!=x['body'],'unchanged FB text')
                changes.append(dict(op=op,target=e.target,previous=old,body=x['body'],affected=m.deepcopy(refs['instances'])))
        elif op=='use_block':
            check(e.target in decl and e.source in units and e.source in blocks,'select declaration and local definition')
            owner,inst=decl[e.target]
            check(owner['kind'] in ('ProgramST','FunctionBlockST') and owner['editable'] and inst['custom'] and inst['template'] in units,'include original local definition and ST caller')
            prev=units[inst['template']];dest=units[e.source]
            check(dest['editable'] and prev['id']!=dest['id'] and m.shape(prev)==m.shape(dest),'expected another compatible definition')
            if owner['id'] in blocks:callers(owner['id'])
            m.definition(prev,units);m.definition(dest,units)
            link=dict(id=e.target,unit=owner['id'])
            for block in [blocks[prev['id']],blocks[e.source]]:check(block['uses']==len(block['instances'])<128,'truncated reference list')
            check(link in blocks[prev['id']]['instances'],'declaration mismatch')
            blocks[prev['id']]['instances'].remove(link);blocks[prev['id']]['uses']-=1
            blocks[e.source]['instances'].append(link);blocks[e.source]['instances'].sort(key=lambda r:r['id']);blocks[e.source]['uses']+=1
            inst.update(template=e.source,type=dest['name'])
            changes.append(dict(**args,previous=prev['id'],caller=owner['id']))
        else:
            check(e.target in pins,'select target program input')
            dst,p=pins[e.target]
            check(dst['kind'].startswith('Program') and dst['editable'] and p['access']=='Input' and
                  p['type'] in ('BOOL','INT','DINT','REAL') and len(p['providers'])<=1,'expected a local scalar input')
            old=m.deepcopy(p['providers'])
            if old:
                check(old[0]['id'] in pins and old[0]['unit'] in units and units[old[0]['unit']]['editable']
                      and pins[old[0]['id']][1]['access']=='Output','external provider or unselected upstream program')
            if op=='connect':
                check(e.source in pins,'select source program output')
                src,q=pins[e.source]
                check(src['kind'].startswith('Program') and src['editable'] and src!=dst and q['access']=='Output' and
                      q['type']==p['type'],'direction, type or ownership mismatch')
                p['providers']=[dict(id=e.source,unit=src['id'],type=q['type'])]
            else:p['providers']=[]
            check(old!=p['providers'],'unchanged or missing link')
            changes.append(dict(**args,program=dst['id'],previous=old,providers=p['providers']))
        raw.append(args)
    check(len(copies)+len(units)<=32,'selection plus copies exceeds 32')
    report=m.diagnose(expected)
    check(not report['errors'] and not any(v['code'] in ('LINK_OUTSIDE','FB_NOT_SELECTED','ST_UNAVAILABLE') for v in report['diagnostics']),
          'resolve errors and select all required dependencies. '+str(report['diagnostics'][:3])[:400])
    return expected,copies,raw,changes,report

def verify(expected,copies,created,after):
    check(len(created)==len(copies) and len(set(created))==len(created),'missing or duplicate copied FB')
    want=m.deepcopy(expected)
    used={p['id'] for u in want['units'] for p in u['pins']}
    check(len(after['units'])==len(want['units'])+len(copies),'unit count')
    nested_ids=[]
    old_ids=set(m.index(expected)[2])
    for u,a in zip(want['units'],after['units']):
        for inst,got in zip(u['instances'],a['instances']):
            if inst['id']>=0:continue
            k=got['id']
            check(k>0 and k not in old_ids and k not in nested_ids,'reused nested ID')
            refs=next(b for b in want['blocks'] if b['id']==inst['template'])['instances']
            ref=next(r for r in refs if r['id']==inst['id'])
            ref['id']=inst['id']=k
            nested_ids.append(k)
            refs.sort(key=lambda r:r['id'])
    for k,clone in zip(created,copies):
        actual=after['units'][len(want['units'])]
        check(k==actual['id'] and k not in {u['id'] for u in want['blocks']} and len(clone['pins'])==len(actual['pins']),'new definition identity')
        new=m.deepcopy(clone);new['id']=k
        for p,q in zip(new['pins'],actual['pins']):
            check(q['id'] not in used,'reused port ID')
            p['id']=q['id'];used.add(q['id'])
        want['units'].append(new)
        want['blocks'].append(dict(id=k,name=new['name'],uses=0,instances=[]))
    want['blocks'].sort(key=lambda x:x['id'])
    check(after==want,'unexpected change in selected interfaces, links, ST text or declaration references')
    return dict(unchanged_port_ids=len(used)-sum(len(u['pins']) for u in copies),created=created,nested_ids=nested_ids,verified_units=len(want['units']))

def browse(revision,parent,query,offset,limit):
    check(0<parent<2**63 and len(query)<=80 and 0<=offset<2**31 and 1<=limit<=100,'browse bounds')
    with n.store.editor_lock():
        h=n.head()
        check(h['revision']==revision,'stale revision')
        with n.scratch(n.directory(revision),h['files']) as job:
            params=dict(parent=parent,query=query,offset=offset,limit=limit)
            result=n.store.invoke(job,'native',dict(job=job,logic=dict(units=[],browse=params)))
            return dict(revision=revision,**result)

def execute(mode,revision,unit_ids,edits=None,plan_id=None,frames=None):
    try:return _execute(mode,revision,unit_ids,edits,plan_id,frames)
    except (ValueError,RecursionError) as exc:raise n.ToolError('ST validation: '+str(exc).splitlines()[0][:280]) from exc

def _execute(mode,revision,unit_ids,edits,plan_id,frames):
    if mode in ('test','bits','timer') or frames is not None:check(n.os.getenv('MS4D_TRUSTED_TEST_HOST')=='1','Runtime disabled')
    check(len(unit_ids)<=32 and len(set(unit_ids))==len(unit_ids) and all(type(i)==int and 0<i<2**63 for i in unit_ids)
          and (unit_ids or mode=='library'),'select 1..32 distinct local unit IDs')
    with n.store.editor_lock():
        h=n.head()
        check(h['revision']==revision,'stale revision')
        with n.scratch(n.directory(revision),h['files']) as job:
            def invoke(ids,changes=None):
                return n.store.invoke(job,'native',dict(job=job,logic=dict(units=ids,changes=changes)))
            before=invoke(unit_ids)
            key=m.st.digest(before)
            info=dict(revision=revision,snapshot_id=key)
            if mode=='timer':
                if __package__:from . import logic_timer
                else:import logic_timer
                return dict(info,runtime=logic_timer.test(before['units'][0],edits))
            if mode=='bits':
                if __package__:from . import logic_bits
                else:import logic_bits
                return dict(info,runtime=logic_bits.test(before['units'][0],edits))
            if mode=='library':return dict(info,libraries=before['libraries'],blocks=before['blocks'],enums=before.get('enums',[]))
            if mode=='inspect':
                spans=[dict(unit=u['id'],tokens=m.existing.editable_tokens(u)) for u in before['units'] if u['kind']=='FunctionBlockST']
                return dict(info,units=before['units'],token_index=spans,**m.diagnose(before))
            if mode=='diagnose':
                ids=[x['id'] for x in before['units'] if x['kind'] in ('ProgramFBD','ProgramLD')]
                graphs=n.store.invoke(job,'native',dict(job=job,programs=ids)) if ids else []
                selected={u['id']:u for u in before['units']}
                drafted=set()
                for draft in edits or []:
                    u=selected.get(draft.unit_id)
                    check(u and u['kind'] in ('ProgramST','FunctionBlockST') and u['id'] not in drafted,'unique ST draft required')
                    drafted.add(u['id']);u['body']=draft.body
                return dict(info,draft_ids=sorted(drafted),saved=False,**m.diagnose(before,graphs))
            if mode=='test':return dict(info,runtime=logic_runtime.test(before,frames))
            expected,copies,raw,changes,report=apply_model(before,edits)
            if frames is not None:logic_runtime.recipe(expected,frames)
            token=m.st.digest([n.store.VERSION,h['files'],revision,key,raw,[v.model_dump() for v in frames] if frames!=None else None])
            if mode=='plan':
                return dict(info,plan_id=token,saved=False,changes=changes,diagnostics=report['diagnostics'],test_runtime=frames!=None)
            check(mode=='apply' and token==plan_id,'plan mismatch')
            result=invoke(unit_ids,raw)
            created=result.pop('created')
            check(dict(result,created=[])==before,'unexpected pre-edit snapshot')
            saved=invoke(unit_ids+created)
            audit=verify(expected,copies,created,saved)
            runtime=None
            if frames is not None:
                runtime=logic_runtime.test(saved,frames)
                if not runtime['passed'] or not runtime['stopped']:
                    failed=[r for r in runtime['checks'] if not r['passed']]
                    check(False,'replay failed, unchanged revision. '+str(failed[:4]))
            n.publish(job,h['rows'],revision)
            return dict(status='saved',parent=revision,revision=job,plan_id=token,before_id=key,snapshot_id=m.st.digest(saved),
                        reopened=True,source_compiled=False,units=saved['units'],audit=audit,runtime=runtime,**m.diagnose(saved))
