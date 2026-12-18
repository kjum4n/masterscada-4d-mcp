"""Typed native diagrams for the private Examples lab. No arbitrary editor commands."""
from __future__ import annotations
import json,os
from pathlib import Path
from contextlib import ExitStack
from typing import Literal
from pydantic import StrictInt,Field
from mcp.server.mcpserver.exceptions import ToolError
if __package__:from . import demo_st as st,demo_bench
else:import demo_st as st,demo_bench

class Block(st.Model):
    name:str
    type:Literal['AND','OR','XOR','NOT','TON','TOF','TP','R_TRIG','F_TRIG','SR','RS','CTU','CTD','CTUD']
    pv:StrictInt|None=Field(default=None,ge=1,le=32767)
    pt_ms:StrictInt|None=Field(default=None,ge=1,le=600000)
    x:StrictInt=Field(default=300,ge=80,le=10000)
    y:StrictInt=Field(default=100,ge=20,le=10000)
class Wire(st.Model):
    source:str=Field(max_length=50)
    target:str=Field(max_length=50)
class Contact(st.Model):
    variable:str
    mode:Literal['None','Inverse','Rising','Falling']='None'
class Parallel(st.Model):
    branches:list[list[Contact]]=Field(min_length=2,max_length=8)
class Rung(st.Model):
    parts:list[Contact|Parallel]=Field(min_length=1,max_length=24)
    coil:str
    mode:Literal['None','Inverse','Set','Reset','Rising','Falling']='None'
class Spec(st.Model):
    language:Literal['FBD','LAD']
    owner:str
    name:str
    inputs:list[str]=Field(min_length=1,max_length=24)
    outputs:list[str]=Field(min_length=1,max_length=16)
    blocks:list[Block]=Field(default_factory=list,max_length=48)
    wires:list[Wire]=Field(default_factory=list,max_length=128)
    rungs:list[Rung]=Field(default_factory=list,max_length=24)

GATES={g:['IN1','IN2'] for g in ('AND','OR','XOR')}
GATES.update(NOT=['IN'],R_TRIG=['CLK'],F_TRIG=['CLK'],RS=['S','R1'],SR=['S1','R'])
TIMERS=('TON','TOF','TP')
GATES.update({k:['IN'] for k in TIMERS})
COUNTERS=('CTU','CTD','CTUD')
GATES.update(CTU=['CU','R'],CTD=['CD','LD'],CTUD=['CU','R','CD','LD'])
OUT={k:['Q1' if k in ('SR','RS') else 'Q'] for k in GATES}
OUT.update(CTU=['Q','CV'],CTD=['Q','CV'],CTUD=['QU','QD','CV'])

def numeric_outputs(s):
    return {w.target for w in s.wires if w.source.endswith('.CV') and w.target in s.outputs}

def partial(old,new):
    if not old or not old.blocks or [b.name for b in old.blocks]!=[b.name for b in new.blocks]:return False
    basic={'AND','OR','NOT','XOR'}
    return all(a==b or (a.type not in basic and b.type not in basic) for a,b in zip(old.blocks,new.blocks))

def check(ok,msg):
    if not ok:raise ToolError('Diagram: '+msg)

def validate(s):
    names={'VECTORDRIVER'}
    for key in [s.owner,s.name,*s.inputs,*s.outputs,*(n.name for n in s.blocks)]:
        name=st.identifier(key).upper()
        check(name not in names,'duplicate or reserved name '+name)
        names.add(name)
    if s.language=='LAD' and not s.blocks:
        check(s.rungs and not s.blocks and not s.wires,'LAD requires rungs only')
        contacts=0
        written={}
        for rung in s.rungs:
            check(rung.coil in s.outputs,'unknown coil '+rung.coil[:40])
            written.setdefault(rung.coil,[]).append(rung.mode)
            for part in rung.parts:
                branches=part.branches if isinstance(part,Parallel) else [[part]]
                for arm in branches:
                    check(1<=len(arm)<=16,'branch requires 1..16 contacts')
                    for c in arm:
                        check(c.variable in s.inputs+s.outputs,'unknown contact '+c.variable[:40])
                        contacts+=1
        check(contacts<=128,'maximum 128 contacts')
        check(set(written)==set(s.outputs),'every output needs a coil')
        for modes in written.values():
            check(len(modes)==1 or sorted(modes)==['Reset','Set'],'multiple coils require one Set/Reset pair')
    else:
        check(s.blocks and s.wires and not s.rungs,'FBD requires blocks and wires only')
        if s.language=='LAD':
            check(all(family(b.type) for b in s.blocks),'LD function block lines support timers, triggers and counters only')
            check(all(w.source in s.inputs or w.target in s.outputs for w in s.wires),'use explicit program parameters for each LD function block')
        sources=set(s.inputs)
        targets=set(s.outputs)
        for i,n in enumerate(s.blocks):
            for other in (s.blocks[:i] if s.language=='FBD' else []):
                check(abs(n.x-other.x)>=150 or abs(n.y-other.y)>=110,'overlapping blocks '+n.name+' and '+other.name)
            targets.update(n.name+'.'+k for k in GATES[n.type])
            check((n.type in TIMERS)==(n.pt_ms is not None),'specify pt_ms only and always for timers')
            check((n.type in COUNTERS)==(n.pv is not None),'specify pv only and always for counters')
            sources.update(n.name+'.'+port for port in OUT[n.type])
        incoming={}
        for w in s.wires:
            check(w.source in sources,'unknown wire source '+w.source)
            check(w.target in targets,'unknown wire target '+w.target)
            check(not w.source.endswith('.CV') or w.target in s.outputs,'INT CV requires a dedicated program output')
            check(w.target not in incoming,'multiple drivers for '+w.target)
            check('.' in w.source or '.' in w.target,'connect through a block')
            incoming[w.target]=w.source
        check(targets==set(incoming),'unconnected pins '+', '.join(sorted(targets-set(incoming)))[:180])
        gates={n.name:n for n in s.blocks}
        visited=set()
        def visit(signal,active):
            if '.' not in signal:return
            key=signal.split('.')[0]
            check(key not in active,'cycle at '+key)
            if key in visited:return
            for pin in GATES[gates[key].type]:visit(incoming[key+'.'+pin],active|{key})
            visited.add(key)
        for dest in s.outputs:visit(incoming[dest],set())
        check(len(visited)==len(gates),'block not connected to an output')
    return s

def graph(s):return s.model_dump(exclude={'owner'},exclude_none=True)
def signature(s):return s.language,s.owner,s.name,s.inputs,s.outputs,numeric_outputs(s)

def recipe(s,previous=None,frames=None):
    validate(s)
    nums=numeric_outputs(s)
    attrs=[dict(name=k,type='INT' if k in nums else 'BOOL',value='0' if k in nums else 'False') for k in s.inputs+s.outputs]
    steps=[dict(op='isolate_example'),dict(op='object',name=s.owner,parent=[],parameters=attrs)]
    if frames is not None:
        check(1<=len(frames)<=64 and all(a.scan<b.scan for a,b in zip(frames,frames[1:])),'1..64 frames, increasing scan numbers')
        count=0
        body=['ScanNo := ScanNo + 1;']
        for frame in frames:
            check(frame.inputs or frame.expect,'empty frame')
            for k,v in frame.inputs.items():
                check(k in s.inputs and type(v) is bool,'expected BOOL input '+k[:42])
                body.append(f'IF ScanNo = {frame.scan} THEN {k} := {str(v).upper()}; END_IF;')
            for k,v in frame.expect.items():
                check(k in s.outputs,'unknown output '+k[:42])
                st.number('INT' if k in nums else 'BOOL',v)
                count+=1
        check(1<=count<=256,'1..256 output checks required')
        attrs.append(dict(name='ScanNo',type='INT',value='0'))
        pins=[dict(name=p['name'],type=p['type'],direction='output',initial=p['value']) for p in attrs if p['name'] not in s.outputs]
        steps.append(dict(op='structured',parent=[s.owner],unit=dict(name='VectorDriver',variables=pins,
                     body='\n'.join(body),blocks=[],definitions=[])))
    steps.append(dict(op='graph',parent=[s.owner],graph=graph(s),previous=graph(previous) if previous else None))
    return dict(steps=steps)

def preview(spec):
    if __package__:from .diagram_svg import render
    else:from diagram_svg import render
    try:validate(spec)
    except ValueError as exc:raise ToolError('Diagram validation: '+str(exc)[:260]) from exc
    return dict(format='image/svg+xml',source='spec',native_render=False,
                content_id=st.digest(spec.model_dump(exclude_none=True)),svg=render(spec,GATES,OUT))

def catalog():
    examples={}
    for typ in ('fbd','lad'):
        data=json.loads((Path(__file__).resolve().parents[1]/'work/dev8'/(typ+'_example.json')).read_bytes())
        recipe(Spec.model_validate(data['spec']),frames=[st.Frame.model_validate(f) for f in data['frames']])
        examples[typ]=data
    for name in ('fbd_edit','lad_edit','fbd_timers','fbd_counters','lad_blocks'):
        data=json.loads((Path(__file__).resolve().parents[1]/'work/dev8'/(name+'.json')).read_bytes())
        recipe(Spec.model_validate(data['spec']),frames=[st.Frame.model_validate(f) for f in data['frames']])
        examples[name]=data
    return dict(examples=examples,blocks=GATES,outputs=OUT,timer_pt_ms=[1,600000],counter_pv=[1,32767],types={'CV':'INT','logic':'BOOL'},
                contact_modes=['None','Inverse','Rising','Falling'],coil_modes=['None','Inverse','Set','Reset','Rising','Falling'],
                editing='Inspect a managed diagram. Keep language, owner, program and ordered I/O unchanged. Submit its full replacement via plan and apply.',
                limits=dict(blocks=48,wires=128,rungs=24,contacts=128,branches=8))

def known(rows,rev):
    programs={}
    while rev!='baseline':
        row=rows[rev]
        if 'diagram_spec' in row:
            s=validate(Spec.model_validate(row['diagram_spec']))
            check(st.digest(s.model_dump(exclude_none=True))==row.get('content_id'),'invalid diagram record')
            programs.setdefault(s.owner.upper(),s)
        rev=row.get('restored_from',row['parent'])
    return programs

def evaluate(s,frames,rows):
    scans={r['ScanNo']:r for r in rows if type(r.get('ScanNo')) is int}
    state=dict.fromkeys(s.inputs,False)
    checks=[];bad_inputs=[];missing=[]
    for f in frames:
        state.update(f.inputs)
        if not f.expect:continue
        actual=scans.get(f.scan,{})
        if not actual:missing.append(f.scan)
        if any(actual.get(k) is not v for k,v in state.items()):bad_inputs.append(f.scan)
        for k,v in f.expect.items():
            checks.append(dict(scan=f.scan,signal=k,expected=v,actual=actual.get(k),passed=type(actual.get(k)) is type(v) and actual.get(k)==v))
    return dict(passed=bool(checks) and not bad_inputs and all(c['passed'] for c in checks),
                checks=checks,passed_count=sum(c['passed'] for c in checks),missing_scans=missing,
                input_mismatch_scans=bad_inputs,observed_scans=len(scans),first_scan=min(scans,default=None),last_scan=max(scans,default=None))


class Change(st.Model):
    name:str=Field(min_length=1,max_length=40)
    type:Literal['TON','TOF','TP','R_TRIG','F_TRIG','SR','RS','CTU','CTD','CTUD']|None=None
    pt_ms:StrictInt|None=Field(default=None,ge=1,le=600000)
    pv:StrictInt|None=Field(default=None,ge=1,le=32767)
    inputs:dict[str,str]=Field(default_factory=dict,max_length=4)

def family(typ):
    for group in (TIMERS,('R_TRIG','F_TRIG'),('SR','RS'),('CTU','CTD'),('CTUD',)):
        if typ in group:return group
    return ()

def describe_blocks(s):
    check(s.blocks,'use a diagram with function blocks')
    return [dict(**b.model_dump(exclude_none=True),compatible=list(family(b.type)),
              inputs={w.target.split('.')[1]:w.source for w in s.wires if w.target.startswith(b.name+'.')},
              outputs={p:[w.target for w in s.wires if w.source==b.name+'.'+p] for p in OUT[b.type]}) for b in s.blocks]

def one_block(language,owner,program,block):
    check(family(block.type),'choose a timer, counter, edge detector or latch')
    inputs=['Input'+p for p in GATES[block.type]]
    outputs=['Output'+p for p in OUT[block.type]]
    wires=[Wire(source='Input'+p,target=block.name+'.'+p) for p in GATES[block.type]]
    wires.extend(Wire(source=block.name+'.'+p,target='Output'+p) for p in OUT[block.type])
    return validate(Spec(language=language,owner=owner,name=program,inputs=inputs,outputs=outputs,blocks=[block],wires=wires))

def patch(s,edits):
    check(s.blocks,'use a diagram with function blocks')
    check(1<=len(edits)<=48,'use 1..48 named changes')
    target=s.model_copy(deep=True)
    blocks={b.name:b for b in target.blocks}
    seen=set()
    for e in edits:
        check(e.name in blocks and e.name not in seen,'missing or duplicate block '+e.name)
        seen.add(e.name)
        b=blocks[e.name]
        check(e.type or e.pv is not None or e.pt_ms is not None or e.inputs,'empty change')
        if e.type and e.type!=b.type:
            check(e.type in family(b.type),'incompatible replacement for '+b.name)
            rename=dict(zip(GATES[b.type],GATES[e.type],strict=True))
            for w in target.wires:
                if w.target.startswith(b.name+'.'):
                    w.target=b.name+'.'+rename[w.target.split('.')[1]]
            b.type=e.type
        if e.pv is not None:b.pv=e.pv
        if e.pt_ms is not None:b.pt_ms=e.pt_ms
        for port,src in e.inputs.items():
            check(port in GATES[b.type],'unknown input '+port[:42])
            check(1<=len(src)<=50,'invalid source')
            next(w for w in target.wires if w.target==b.name+'.'+port).source=src
    validate(target)
    check(partial(s,target),'not a targeted change')
    return target

def preserve(old,new):
    check(old['id']==new['id'] and old['pins']==new['pins'],'program or external pins changed')
    a=old['diagram'];b=new['diagram']
    original={x['name']:x for x in a['blocks']}
    replaced=[];stable=[]
    for item in b['blocks']:
        key=item['name']
        prev=original[key]
        if prev['type']!=item['type']:
            replaced.append(key)
            continue
        check(all(prev[k]==item[k] for k in ('id','declaration_id','template_id','ports')),'unrelated block changed: '+key)
        stable.append(key)
    edges={(x['source'],x['target']):x for x in b['wires']}
    kept=0
    for wire in a['wires']:
        key=wire['source'],wire['target']
        if key not in edges or any(p.split('.')[0] in replaced for p in key):continue
        check(edges[key]==wire,'unrelated wire changed: '+str(key))
        kept+=1
    return dict(program_id=old['id'],preserved_blocks=stable,replaced_blocks=replaced,unchanged_wires=kept)

def operation(store,action,expected,**kwargs):
    try:return execute(store,action,expected,**kwargs)
    except ValueError as exc:raise ToolError('Diagram validation: '+str(exc)[:260]) from exc

def execute(store,action,expected,*,spec=None,owner=None,plan_id=None,frames=None,edits=None):
    if action=='test':
        check(os.environ.get('MS4D_TRUSTED_TEST_HOST')=='1','Runtime disabled. Requires MS4D_TRUSTED_TEST_HOST=1 on a trusted isolated bench.')
        check(frames,'provide test frames')
    if spec is not None:validate(spec)
    with store.editor_lock(),ExitStack() as stack:
        rev,source,base=store.require_current(expected)
        programs=known(store.timeline(rev)[1],rev)
        if action=='inspect' and owner is None:
            return dict(revision=rev,programs=[dict(owner=p.owner,name=p.name,language=p.language) for p in programs.values()])
        prior=programs.get((spec.owner if spec else st.identifier(owner)).upper())
        if edits is not None:
            check(prior is not None,'no existing managed FBD')
            spec=patch(prior,edits)
        if spec is None:
            check(prior is not None,'no managed diagram for this owner')
            spec=prior
        if prior:check(signature(spec)==signature(prior),'keep language, owner, program and ordered I/O unchanged when editing')
        if prior and prior.language=='LAD' and (prior.blocks or spec.blocks):
            check(partial(prior,spec),'keep LD block order and names unchanged')
        content=st.digest(spec.model_dump(exclude_none=True))
        token=st.digest([store.VERSION,rev,base['sha256'],'diagram',content])
        change='create' if not prior else ('unchanged' if prior==spec else 'replace_logic')
        summary=dict(revision=rev,owner=spec.owner,name=spec.name,language=spec.language,content_id=content)
        if action=='blocks':return dict(summary,blocks=describe_blocks(spec))
        if action=='inspect':return dict(summary,spec=spec.model_dump(exclude_none=True))
        if action=='plan':
            changes={k:dict(before=graph(prior)[k] if prior else [],after=graph(spec)[k])
                     for k in ('blocks','wires','rungs') if (graph(prior)[k] if prior else [])!=graph(spec)[k]}
            if edits is not None:
                summary['edits']=[e.model_dump(exclude_none=True) for e in edits]
                summary['replacement_spec']=spec.model_dump(exclude_none=True)
            return dict(summary,status='preview',plan_id=token,operation=change,changes=changes,
                        inputs=spec.inputs,outputs=spec.outputs,compiled=False,
                        preserves_interface=bool(prior),numeric_outputs=sorted(numeric_outputs(spec)),partial_edit=change=='replace_logic' and partial(prior,spec),rebuilds_internals=change=='replace_logic' and not partial(prior,spec))
        if action=='apply':
            check(plan_id==token,'plan mismatch')
            if change=='unchanged':return dict(summary,status=change)
        if action=='test':source,base=store.checked('baseline')
        req=recipe(spec,frames=frames if action=='test' else None)
        stage=stack.enter_context(store.stage_from(source,base['sha256']))
        before=None
        if action=='apply' and partial(prior,spec):
            baseline_read=store.invoke(stage.name,'verify',recipe(prior))
            check(not baseline_read['changed'],'unexpected pre-edit change')
            before=baseline_read['results'][-1]
        if action!='verify':
            applied=store.invoke(stage.name,'apply',recipe(spec,prior) if action=='apply' else req)
            if action=='apply' and partial(prior,spec):
                check(applied['results'][-1]['partialEdit'],'native partial edit required')
                summary['partial_edit']=True
            if action=='test' or prior is None:
                check(applied['results'][1]['created'] and applied['results'][-1]['created'],'new owner required')
        saved=store.invoke(stage.name,'verify',req)
        check(not saved['changed'],'unexpected changes on readback')
        native=saved['results'][-1]
        if before is not None:summary['preserved']=preserve(before,native)
        scratch=stage
        if action=='apply':
            ready=store.folder_for(stage.name)
            verified=store.digest(ready)
            scratch=stack.enter_context(store.stage_from(ready,verified))
        folder=st.build(store,scratch)
        summary.update(compiled=True,warnings=False,reopened=True,imitation=True,plc_connections=0)
        if action=='test':
            outputs=[[p['id'],p['name'],p['type']] for p in saved['results'][1]['parameters']]
            report=demo_bench.run(store,folder,outputs,{'finish':[0,frames[-1].scan+3]}, {},
                                  judge=lambda rows:evaluate(spec,frames,rows))
            return dict(summary,status='tested',runtime=report)
        if action=='apply':
            rec=store.publish(stage,base,'apply',verified_hash=verified,diagram_spec=spec.model_dump(exclude_none=True),
                              content_id=content,plan_id=token)
            summary.update(previous=rev,revision=rec['revision'],sha256=rec['sha256'])
        return dict(summary,status={'create':'created','replace_logic':'updated'}[change] if action=='apply' else 'verified',native=native)
