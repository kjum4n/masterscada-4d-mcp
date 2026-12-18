"""Bounded changes to editor-owned diagrams. Never recreate an existing program."""
from collections import Counter,defaultdict
from typing import Literal
from pydantic import StrictInt,Field
if __package__:from . import native_program as n
else:import native_program as n
check=n.check
P='MasterSCADA.Program.'
MATH={'ADD','SUB','MUL','DIV'}
Id=StrictInt

class Tap(n.st.Model):
    source:Id=Field(gt=0)
    mode:Literal['None','Inverse']='None'

class Patch(n.st.Model):
    program_id:Id=Field(gt=0)
    op:Literal['rewire','insert_block','remove_block','insert_contact','remove_contact','rebind','layout','tune','insert_branch','add_arm','remove_arm','remove_branch']
    target:Id=Field(gt=0)
    source:Id|None=Field(None,gt=0)
    pt_ms:StrictInt|None=Field(None,ge=1,le=600000)
    pv:StrictInt|None=Field(None,ge=1,le=32767)
    branches:list[list[Tap]]|None=Field(None,min_length=1,max_length=8)
    block:Literal['NOT','ADD','SUB','MUL','DIV','TON','TOF','TP','R_TRIG','F_TRIG']|None=None
    constant:StrictInt|None=Field(None,ge=1,le=600000)
    x:StrictInt|None=Field(None,ge=0,le=10000)
    y:StrictInt|None=Field(None,ge=0,le=10000)
    mode:Literal['None','Inverse']|None=None

def fields(ops):
    check(1<=len(ops)<=32,'expected 1..32 edits')
    by=defaultdict(list)
    for m in ops:
        keys={'program_id','op','target'}
        if m.op in ('insert_branch','add_arm'):
            keys.add('branches')
            check(m.branches and (len(m.branches)==1 if m.op=='add_arm' else len(m.branches)>=2)
                  and all(1<=len(arm)<=16 for arm in m.branches),'branch size')
        if m.op=='layout':
            check(m.target==m.program_id,'layout target must be program ID')
            if m.x!=None or m.y!=None:keys.update(('x','y'))
        if m.op=='tune':
            check(m.block or m.pt_ms or m.pv,'empty block change')
            keys.update(k for k in ('block','pt_ms','pv') if getattr(m,k)!=None)
        if m.op in ('rebind','rewire','insert_contact'):keys.add('source')
        if m.op=='insert_contact':keys.add('mode')
        if m.op=='insert_block':
            check(m.block in MATH|{'NOT'},'unsupported insertion')
            keys.update(('x','y','block'))
            if m.block!='NOT':keys.add('constant')
        check(set(m.model_dump(exclude_none=True))==keys,'missing or extra fields for '+m.op)
        by[m.program_id].append(m)
    check(len(by)<=8,'maximum eight programs')
    for batch in by.values():
        check(len({x.target for x in batch})==len(batch),'duplicate target')
        check(len(batch)==1 or all(x.op in ('layout','tune') for x in batch) or len({x.op for x in batch})==1 and batch[0].op in ('rebind','rewire'),
              'one structural edit or several simultaneous source changes per program')
    return by

def nodes(d):
    def visit(items):
        for x in items:
            yield x
            yield from visit(x['children'] or [])
    return {x['id']:x for x in visit(d['nodes'])}

def wires(d):
    check(all(e['source'] and e['target'] for e in d['edges']),'unresolved endpoint')
    return {e['id']:(e['source']['id'],e['target']['id']) for e in d['edges']}

def validate_lad(d,ops):
    items=nodes(d)
    pins={p['id']:p for p in d['pins']}
    parents={c['id']:p for p in items.values() for c in p['children'] or []}
    changes=[]
    for op in ops:
        x=items.get(op.target)
        check(x and x['kind'] in (P+'Contact',P+'Coil') and x['reference'] in pins and
              op.target in parents and parents[op.target]['kind']==P+'PowerLine','local ladder device required')
        siblings=parents[op.target]['children']
        if op.op=='remove_contact':
            check(x['kind']==P+'Contact' and any(c!=x and c['kind'] in (P+'PowerBranch',P+'Contact') for c in siblings),'cannot empty a line')
        else:
            check(op.op in ('insert_contact','rebind'),'expected ladder edit')
            pin=pins.get(op.source)
            coil=op.op=='rebind' and x['kind']==P+'Coil'
            check(pin and pin['type']=='BOOL' and pin['access']==('Output' if coil else 'Input')
                  and pin['key'] not in ('En','EnO'),'local BOOL pin of matching direction required')
            if op.op=='rebind':check(op.source!=x['reference'],'same reference')
        changes.append(dict(**op.model_dump(exclude_none=True),line=parents[op.target]['id'],old_reference=x['reference']))
    mapping={o.target:o.source for o in ops if o.op=='rebind'}
    outputs=[mapping.get(x['id'],x['reference']) for x in items.values() if x['kind']==P+'Coil']
    check(len(set(outputs))==len(outputs),'multiple coils for one output')
    return changes

def validate_fbd(d,ops):
    items=nodes(d)
    edges=wires(d)
    check(len(set(b for a,b in edges.values()))==len(edges),'multiple drivers')
    ports={p['port']['id']:p['port'] for x in items.values() for p in x['ports'] or []}
    owner={p['port']['id']:x['id'] for x in items.values() for p in x['ports'] or []}
    sources={e['source']['id']:e['source'] for e in d['edges']}
    sources.update({k:v for k,v in ports.items() if v['access']=='Output'})
    sources.update({p['id']:p for p in d['pins'] if p['access']=='Input'})
    locked={e['id'] for e in d['edges'] if e['modifier']}
    def family(t):
        if t in ('SINT','INT','DINT','LINT','USINT','UINT','UDINT','ULINT','REAL','LREAL','ANY_NUM','ANY_MAGNITUDE','ANY_INT','SYSTEM_LINT_PARAM'):return 'number'
        if t=='BOOL':return 'bit'
        return None
    result=[]
    def usable(k):
        check(k in edges and k not in locked,'missing or modified wire')
        return edges[k]
    new=edges.copy()
    for op in ops:
        info=op.model_dump(exclude_none=True)
        if op.op=='remove_block':
            x=items.get(op.target)
            check(x and x['kind']==P+'POUTypeUsage' and x['type'] in MATH|{'NOT'} and x['reference']==x['template'],'cannot bypass this node')
            incoming=[k for k,(a,b) in edges.items() if owner.get(b)==op.target]
            outgoing=[k for k,(a,b) in edges.items() if owner.get(a)==op.target]
            check(len(incoming)==1 and outgoing,'expected one input and at least one consumer')
            a,b=usable(incoming[0])
            check(ports[b]['name']==('IN' if x['type']=='NOT' else 'IN1'),'unexpected input')
            new.pop(incoming[0])
            for k in outgoing:
                f,t=usable(k)
                check(ports[f]['name']=='Q' and a!=f,'unexpected output')
                new[k]=(a,t)
            result.append(dict(**info,removed=incoming+outgoing,bypass_source=a,consumers=[new[k][1] for k in outgoing]))
            continue
        check(op.op in ('insert_block','rewire'),'expected FBD edit')
        a,b=usable(op.target)
        typ=family(sources[a]['type'])
        check(typ and sources[a]['name'] not in ('En','EnO'),'unsupported source')
        if op.op=='insert_block':
            check(typ==('bit' if op.block=='NOT' else 'number'),'incompatible block')
            check(all(abs(float(z['x'] or 0)-op.x)>=160 or abs(float(z['y'] or 0)-op.y)>=110 for z in items.values()),'position too close to another node')
        else:
            check(op.source in sources and op.source!=a and sources[op.source]['name'] not in ('En','EnO')
                  and family(sources[op.source]['type'])==typ,'unknown, same or incompatible source')
            new[op.target]=(op.source,b)
        result.append(dict(**info,old_source=a,destination=b))
    # Check the final graph, not intermediate states of a wire permutation.
    pred=defaultdict(set)
    for a,b in new.values():
        if a in owner and b in owner:pred[owner[b]].add(owner[a])
    seen=set()
    def visit(k,path):
        check(k not in path,'combinational cycle')
        if k in seen:return
        check(len(path)<256,'dependency depth')
        for dep in pred[k]:visit(dep,path|{k})
        seen.add(k)
    for k in items:visit(k,set())
    return result

def verify(before,after,ops,plan):
    check(all(before[k]==after[k] for k in ('id','name','language','pins','editable')),'program interface changed')
    prior=nodes(before);actual=nodes(after)
    added=actual.keys()-prior.keys();removed=prior.keys()-actual.keys()
    m=ops[0]
    check(len(added)==int(m.op in ('insert_contact','insert_block')) and
          removed==({m.target} if m.op in ('remove_block','remove_contact') else set()),'unexpected node set')
    old_wires=wires(before)
    expected=old_wires.copy()
    changed=set()
    prior_order={k:[c['id'] for c in x['children'] or []] for k,x in prior.items()}
    prior_order[None]=[x['id'] for x in before['nodes']]
    if m.op=='insert_block':
        x=actual[next(iter(added))]
        check(x['kind']==P+'POUTypeUsage' and x['type']==m.block and x['template']==x['reference']
              and (x['x'],x['y'])==(m.x,m.y),'incorrect inserted block or position')
        ports={p['port']['name']:p for p in x['ports']}
        if m.block!='NOT':check(ports['IN2']['value']==str(m.constant) and ports['IN2']['field']=='constant','literal readback')
        a,b=expected.pop(m.target)
        expected[-1]=(a,ports['IN' if m.block=='NOT' else 'IN1']['port']['id'])
        expected[-2]=(ports['Q']['port']['id'],b)
        changed.add(m.target)
    if m.op=='remove_block':
        info=plan[0]
        changed.update(info['removed'])
        for k in changed:expected.pop(k)
        for i,t in enumerate(info['consumers']):expected[-1-i]=(info['bypass_source'],t)
    if m.op=='rewire':
        for x in ops:
            expected[x.target]=(x.source,expected[x.target][1])
            changed.add(x.target)
    if m.op=='insert_contact':
        x=actual[next(iter(added))]
        check(x['kind']==P+'Contact' and x['reference']==m.source and x['value']==m.mode,'wrong contact')
        order=prior_order[plan[0]['line']]
        order.insert(order.index(m.target),x['id'])
    for parent,order in prior_order.items():
        if parent in removed:continue
        children=after['nodes'] if parent is None else actual[parent]['children'] or []
        check([x['id'] for x in children if x['id'] not in added or m.op=='insert_contact']==[i for i in order if i not in removed],'line or branch order changed')
    replaced={o.target:o.source for o in ops if o.op=='rebind'}
    for k in prior.keys()&actual.keys():
        old=prior[k];new=actual[k]
        skip={'children','SiblingIndex'}
        if k in replaced:
            check(new['reference']==new['template']==replaced[k],'incorrect ladder reference')
            skip.update(('name','template','reference'))
        check(all(old[f]==new[f] for f in old if f not in skip),'unrequested change to node '+str(k))
    check(Counter(wires(after).values())==Counter(expected.values()),'unexpected endpoints')
    saved={e['id']:e for e in after['edges']}
    stable=[e for e in before['edges'] if e['id'] not in changed]
    check(all(saved.get(e['id'])==e for e in stable),'untouched wire changed')
    check(all(not e['modifier'] for i,e in saved.items() if i not in old_wires or i in changed),'new modifier')
    return dict(program_id=before['id'],preserved_nodes=len(prior)-len(removed),preserved_wires=len(stable),
                added=sorted(added),removed=sorted(removed),rebound=sorted(replaced),replaced_wires=sorted(changed),
                added_wires=sorted(saved.keys()-old_wires.keys()),order_checked=True)

def execute(mode,revision,edits,plan_id=None,test_runtime=False):
    if __package__:from . import native_advanced as adv
    else:import native_advanced as adv
    by=fields(edits)
    check(not test_runtime or (len(by)<=2 and n.os.getenv('MS4D_TRUSTED_TEST_HOST')=='1'),'Runtime disabled or too many programs')
    with n.store.editor_lock():
        h=n.head()
        check(h['revision']==revision,'stale revision')
        check(set(by)<={r['id'] for r in h['rows']},'unknown program')
        with n.scratch(n.directory(revision),h['files']) as job:
            def invoke(ops=None):
                return n.store.invoke(job,'native',dict(job=job,programs=list(by),operations=ops))
            before=invoke()
            changes=[]
            for d in before:
                check(d['editable'],'inherited or read-only')
                validator=validate_lad if d['language']=='LAD' else validate_fbd
                if by[d['id']][0].op in adv.OPS:validator=adv.validate
                changes.append(validator(d,by[d['id']]))
            digest=n.st.digest(before)
            token=n.st.digest([n.store.VERSION,revision,h['files'],digest,changes,test_runtime])
            unchanged=all(p['op']=='layout' and sorted(p['previous'],key=lambda v:v['id'])==sorted(p['positions'],key=lambda v:v['id'])
                          for group in changes for p in group)
            if mode=='plan':
                return dict(revision=revision,plan_id=token,unchanged=unchanged,before_id=digest,changes=changes,test_runtime=test_runtime,
                            scope='offline copy',saved=False)
            check(mode=='apply' and token==plan_id,'plan mismatch')
            raw=[m.model_dump(exclude_none=True) for m in edits]
            coords={x['program_id']:x['positions'] for group in changes for x in group if x['op']=='layout'}
            for m in raw:
                if m['op']=='layout':m['positions']=coords[m['program_id']]
            if unchanged:
                saved=before
            else:
                check(invoke(raw)==before,'editor snapshot changed')
                saved=invoke()
            check(len(saved)==len(before),'missing readback')
            audit=[(adv.verify if p[0]['op'] in adv.OPS else verify)(a,b,by[a['id']],p) for a,b,p in zip(before,saved,changes)]
            runtime=None
            if test_runtime:
                if __package__:from . import native_batch
                else:import native_batch
                runtime=native_batch.test(saved)
                if not runtime['passed'] or not runtime['stopped']:
                    failed=[(c['program'],row) for c in runtime.get('cases',[]) for row in c['checks'] if not row['passed']]
                    check(False,'replay failed, revision unchanged. Failed checks '+str(failed[:8])[:1600])
            if unchanged:
                return dict(status='unchanged',revision=revision,plan_id=token,before_id=digest,snapshot_id=digest,
                            source_compiled=False,reopened=False,audit=audit,diagrams=before,runtime=runtime)
            n.publish(job,h['rows'],revision)
            return dict(status='saved',revision=job,parent=revision,plan_id=token,reopened=True,source_compiled=False,
                        before_id=digest,snapshot_id=n.st.digest(saved),audit=audit,diagrams=saved,runtime=runtime)
