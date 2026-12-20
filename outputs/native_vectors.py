"""Bounded BOOL transition tables for independent native diagrams."""
if __package__:from . import native_program as n
else:import native_program as n
check=n.check
P='MasterSCADA.Program.'

def ladder(graph,names,output):
    check(len(graph['nodes'])==1 and not graph['edges'] and graph['nodes'][0]['kind']==P+'PowerLine','one contact line required')
    line=graph['nodes'][0]['children'] or []
    check(2<=len(line)<=25,'select a contact network with one coil')
    coil=line[-1]
    check(coil['kind']==P+'Coil' and coil['reference']==output and coil['value'] in ('None','Inverse'),'expected one BOOL coil')
    seen=set()
    def contact(row):
        pin=row.get('reference')
        check(row['kind']==P+'Contact' and row['value'] in ('None','Inverse') and
              (pin in names or pin==output),'unsupported contact reference or modifier')
        seen.add(pin)
        return dict(variable=names.get(pin,'OutputQ'),mode=row['value'])
    parts=[]
    for item in line[:-1]:
        if item['kind']==P+'PowerBranch':
            arms=item['children'] or []
            check(2<=len(arms)<=8 and all(a['kind']==P+'PowerLine' and 1<=len(a['children'] or [])<=16 for a in arms),'unsupported branch')
            parts.append(dict(branches=[[contact(x) for x in arm['children']] for arm in arms]))
        else:parts.append(contact(item))
    check(set(names)<=seen,'unused inputs')
    spec=n.dg.Spec(language='LAD',owner='ContactBench',name='LadderTest',inputs=list(names.values()),outputs=['OutputQ'],
                   rungs=[dict(parts=parts,coil='OutputQ',mode=coil['value'])])
    def evaluate(values,previous):
        def closed(c):
            value=previous if c['variable']=='OutputQ' else values[c['variable']]
            return value^(c['mode']=='Inverse')
        return all(any(all(closed(c) for c in arm) for arm in item['branches']) if 'branches' in item else closed(item)
                   for item in parts)^(coil['value']=='Inverse')
    return spec,evaluate,output in seen

def gates(graph,names,output):
    check(1<=len(graph['nodes'])<=16,'select 1..16 boolean gates')
    blocks=[]
    sources=dict(names)
    targets={output:'OutputQ'}
    used=set(names)|{output}
    for i,row in enumerate(graph['nodes']):
        typ=row.get('type')
        check(typ in ('AND','OR','XOR','NOT') and row['kind']==P+'POUTypeUsage','unsupported gate')
        ports=row['ports'] or []
        pins={p['port']['name']:p for p in ports}
        check(len(ports)==len(pins) and set(pins)=={'En','EnO','Q',*n.dg.GATES[typ]} and
              pins['En']['free'] and pins['En']['value']=='True','expected enabled, standard gate pins')
        label='Gate'+str(i+1)
        blocks.append(dict(name=label,type=typ,x=160+230*(i%4),y=70+180*(i//4)))
        for k,pin in pins.items():
            pid=pin['port']['id']
            check(pid not in used,'duplicate port')
            used.add(pid)
            if k=='Q':sources[pid]=label+'.Q'
            if k in n.dg.GATES[typ]:targets[pid]=label+'.'+k
    wires=[]
    for edge in graph['edges']:
        first=edge.get('source') or {}
        last=edge.get('target') or {}
        check(edge.get('modifier') in (None,'','None') and first.get('id') in sources and
              last.get('id') in targets,'unresolved, modified or unsupported gate connection')
        wires.append(dict(source=sources[first['id']],target=targets[last['id']]))
    check(set(names.values())<={w['source'] for w in wires},'unused inputs')
    spec=n.dg.Spec(language='FBD',owner='GateBench',name='BooleanTest',inputs=list(names.values()),outputs=['OutputQ'],
                   blocks=blocks,wires=wires)
    n.dg.validate(spec)
    lookup={w['target']:w['source'] for w in wires}
    kinds={r['name']:r['type'] for r in blocks}
    def evaluate(values,previous):
        cache=dict(values)
        def value(src):
            if src in cache:return cache[src]
            key=src.split('.')[0]
            kind=kinds[key]
            args=[value(lookup[key+'.'+arg]) for arg in n.dg.GATES[kind]]
            result=(not args[0]) if kind=='NOT' else all(args) if kind=='AND' else any(args) if kind=='OR' else args[0]^args[1]
            cache[src]=result
            return result
        return value(lookup['OutputQ'])
    return spec,evaluate,False

def influence(rows,inputs):
    def key(v,prior):return tuple(v[name] for name in inputs)+(prior,)
    lookup={key(x['inputs'],x['previous']):x['expected'] for x in rows}
    out={}
    for alias in inputs:
        changed=raised=lowered=0
        forced={}
        for bit in (False,True):
            states={r['expected'] for r in rows if r['inputs'][alias]==bit}
            if len(states)==1:forced[str(bit).lower()]=next(iter(states))
        for r in rows:
            if r['inputs'][alias]:continue
            new=lookup[key(dict(r['inputs'],**{alias:True}),r['previous'])]
            if new!=r['expected']:
                changed+=1
                raised+=int(new)
                lowered+=int(not new)
        out[alias]=dict(comparisons=len(rows)//2,changed=changed,raised=raised,lowered=lowered,
                        forced_output=forced,insensitive=not changed)
    return out

def vectors(graph):
    pins=[p for p in graph['pins'] if p.get('key') not in ('En','EnO')]
    inputs=sorted(p['id'] for p in pins if p['access']=='Input')
    outs=[p['id'] for p in pins if p['access']=='Output']
    check(1<=len(inputs)<=5 and len(outs)==1 and len(set(inputs+outs))==len(pins)
          and all(p['type']=='BOOL' for p in pins),'select 1..5 BOOL inputs and one BOOL output')
    names={key:'Input'+chr(65+i) for i,key in enumerate(inputs)}
    check(graph['language'] in ('LAD','FBD'),'select LAD or FBD')
    spec,fn,memory=(ladder if graph['language']=='LAD' else gates)(graph,names,outs[0])
    check(not memory or len(inputs)<=3,'feedback requires up to three inputs')
    vectors=[{v:bool(i&(1<<j)) for j,v in enumerate(names.values())} for i in range(2**len(names))]
    forced={}
    for v in vectors:
        zero,one=fn(v,False),fn(v,True)
        check(not zero or one,'oscillating feedback is unsupported')
        if zero==one:forced.setdefault(zero,v)
    check(not memory or len(forced)==2,'both coil states must be reachable by forcing inputs')
    table=[]
    frames=[]
    def emit(v,expected):
        t=30+5*len(frames)
        frames.extend([n.st.Frame(scan=t,inputs=v),n.st.Frame(scan=t+6,expect={'OutputQ':expected})])
        return t+6
    for v in vectors:
        for prior in ([False,True] if memory else [None]):
            preparation=emit(forced[prior],prior) if memory else None
            expected=fn(v,prior)
            table.append(dict(inputs=v,previous=prior,expected=expected,prepare_scan=preparation,check_scan=emit(v,expected)))
    request=n.dg.recipe(spec,frames=frames)
    def judge(rows):return n.dg.evaluate(spec,frames,rows)
    labels={p['id']:p.get('name') for p in pins}
    preview=dict(language=spec.language,feedback=memory,vectors=table,checks=len(frames)//2,
                 input_pins=[dict(id=k,name=labels[k],alias=v) for k,v in names.items()],
                 output_pin=dict(id=outs[0],name=labels[outs[0]],alias='OutputQ'),
                 scope='Steady BOOL values on supported local networks. No timing, task scheduling or field I/O model.')
    preview['influence']=influence(table,list(names.values()))
    return preview,request,judge,frames[-1].scan+18

def transition_checks(windows,rows,steps,inputs,outputs):
    if not windows:return []
    from collections import defaultdict
    samples=defaultdict(list)
    for r in rows:
        if type(r.get('ScanNo')) is int:samples[r['ScanNo']].append(r)
    expected={}
    state=dict.fromkeys(inputs.values(),False)
    events={f.scan:f.inputs for f in steps}
    for scan in range(25,401):
        state.update(events.get(scan,{}))
        expected[scan]=state.copy()
    results=[]
    for w in windows:
        key=outputs[w.signal]
        invalid=[]
        values={}
        for scan in range(w.start,w.end+1):
            items=samples[scan]
            if len(items)!=1:reason='missing' if not items else 'duplicate'
            elif type(items[0].get(key)) is not bool:reason='invalid_value'
            elif any(items[0].get(k) is not v for k,v in expected[scan].items()):reason='input_mismatch'
            else:
                values[scan]=items[0][key]
                continue
            invalid.append(dict(scan=scan,reason=reason))
        changes=[]
        if invalid:status='incomplete'
        elif list(values)!=[r['ScanNo'] for r in rows if type(r.get('ScanNo')) is int and w.start<=r['ScanNo']<=w.end]:
            status='out_of_order'
        else:
            changes=[s for s in range(w.start+1,w.end+1) if values[s]!=values[s-1]]
            if values[w.start]==w.to:status='wrong_initial'
            elif not changes:status='no_transition'
            elif len(changes)>1:status='unstable'
            elif changes[0]<w.earliest:status='early'
            elif changes[0]>w.latest:status='late'
            else:status='passed'
        results.append(dict(**w.model_dump(),status=status,passed=status=='passed',transition_scans=changes,
                            delay_scans=changes[0]-w.start if len(changes)==1 and status!='wrong_initial' else None,
                            invalid_count=len(invalid),invalid=invalid[:12]))
    return results

def sequence(graph,frames,windows=None):
    import re
    lang=graph['language']
    check(lang in ('FBD','LAD') and 1<=len(graph['nodes'])<=24,'select up to 24 standard blocks')
    check(1<=len(frames)<=64,'select 1..64 frames')
    inputs={}
    outputs={}
    used=set()
    source={}
    target={}
    for pin in graph['pins']:
        name=pin['name']
        if pin.get('key') in ('En','EnO'):continue
        check(name and name.isprintable() and len(name)<=96 and name not in inputs and name not in outputs and
              pin['id'] not in used,'expected distinct named pins')
        used.add(pin['id'])
        if pin['access']=='Input' and pin['type']=='BOOL':
            source[pin['id']]=inputs[name]='InPin'+str(len(inputs)+1)
        elif pin['access']=='Output' and pin['type'] in ('BOOL','INT'):
            target[pin['id']]=outputs[name]='OutPin'+str(len(outputs)+1)
        else:check(False,'select BOOL inputs and BOOL or counter INT outputs')
    check(1<=len(inputs)<=12 and 1<=len(outputs)<=12,'select 1..12 inputs and 1..12 outputs')
    blocks=[]
    for i,node in enumerate(graph['nodes']):
        if lang=='LAD':
            check(node['kind']==P+'PowerLine' and len(node.get('children') or [])==1,'expected one block per LAD line')
            node=node['children'][0]
        kind=node.get('type')
        check(kind in n.dg.GATES and node['kind']==P+('POUTypeUsage.LD' if lang=='LAD' else 'POUTypeUsage'),
              'unsupported block')
        pins=node.get('ports') or []
        ports={x['port']['name']:x for x in pins}
        required={'En','EnO',*n.dg.GATES[kind],*n.dg.OUT[kind]}
        if kind in n.dg.TIMERS:required.update(('PT','ET'))
        if kind in n.dg.COUNTERS:required.add('PV')
        check(len(pins)==len(ports) and set(ports)==required and ports['En']['free'] and ports['En']['value']=='True',
              'unsupported port set or enable control')
        label='Block'+str(i+1)
        block=dict(type=kind,name=label,x=180+i%4*260,y=100+i//4*245)
        if kind in n.dg.TIMERS:
            pt=ports['PT']
            check(pt['free'] and pt['field']=='pt' and re.fullmatch('T#[1-9][0-9]{0,5}ms',pt['value'] or ''),'select a local PT literal')
            block['pt_ms']=int(pt['value'][2:-2])
        if kind in n.dg.COUNTERS:
            pv=ports['PV']
            check(pv['free'] and pv['field']=='pv' and re.fullmatch('[1-9][0-9]{0,4}',pv['value'] or ''),'select a local PV literal')
            block['pv']=int(pv['value'])
        for key,pin in ports.items():
            ident=pin['port']['id']
            check(ident not in used,'duplicate port')
            used.add(ident)
            if key in n.dg.GATES[kind]:target[ident]=label+'.'+key
            if key in n.dg.OUT[kind]:source[ident]=label+'.'+key
        blocks.append(block)
    wires=[]
    for edge in graph['edges']:
        a=(edge.get('source') or {}).get('id')
        b=(edge.get('target') or {}).get('id')
        check(a in source and b in target and edge.get('modifier') in (None,'','None'),'unsupported or broken wire')
        wires.append(dict(source=source[a],target=target[b]))
    check(set(inputs.values())<={w['source'] for w in wires},'unused inputs')
    spec=n.dg.Spec(owner='SequenceBench',name='SequenceTest',language=lang,inputs=list(inputs.values()),
                   outputs=list(outputs.values()),blocks=blocks,wires=wires)
    n.dg.validate(spec)
    counter=n.dg.numeric_outputs(spec)
    for pin in graph['pins']:
        if pin['name'] in outputs:
            check((pin['type']=='INT')==(outputs[pin['name']] in counter),'unexpected output type')
    steps=[]
    for f in frames:
        check(set(f.inputs)<=set(inputs) and set(f.expect)<=set(outputs),'unknown sequence pin')
        check(all(type(v) is bool for v in f.inputs.values()) and all(v is not None for v in f.expect.values()),
              'explicit input and expected values required')
        steps.append(n.st.Frame(scan=f.scan,inputs={inputs[k]:v for k,v in f.inputs.items()},
                                expect={outputs[k]:v for k,v in f.expect.items()}))
    windows=windows or []
    check(len(windows)<=16,'at most 16 transition windows')
    for i,w in enumerate(windows):
        check(w.signal in outputs and outputs[w.signal] not in counter,'expected BOOL output for transition')
        check(w.start<w.earliest<=w.latest<=w.end,'invalid transition window')
        check(not any(x.signal==w.signal and x.start<=w.end and x.end>=w.start for x in windows[:i]),'overlapping windows')
        for f in frames:
            if w.signal in f.expect and w.start<=f.scan<=w.end:
                if f.scan<w.earliest:check(f.expect[w.signal]!=w.to,'expected value contradicts transition')
                if f.scan>=w.latest:check(f.expect[w.signal]==w.to,'expected value contradicts transition')
    request=n.dg.recipe(spec,frames=steps)
    def judge(rows):
        result=n.dg.evaluate(spec,steps,rows)
        result['windows']=transition_checks(windows,rows,steps,inputs,outputs)
        result['passed']=result['passed'] and all(x['passed'] for x in result['windows'])
        labels={v:k for k,v in outputs.items()}
        for r in result['checks']:r['signal']=labels[r['signal']]
        return result
    summary=dict(language=lang,inputs=inputs,outputs=outputs,blocks=blocks,wires=wires,frames=len(frames),
                 windows=[w.model_dump() for w in windows],checks=sum(len(x.expect) for x in frames),
                 unverified_outputs=sorted(set(outputs)-{k for x in frames for k in x.expect}-{w.signal for w in windows}),
                 scope='Reconstructed standard blocks only. Boolean inputs start false. Scan numbers refer to the internal test driver, not controller time.')
    return summary,request,judge,max([frames[-1].scan]+[w.end for w in windows])+5

def compare(left,right,bindings=None):
    pins=left['input_pins']
    other=right['input_pins']
    check(len(pins)==len(other),'input counts differ')
    a={x['id']:x for x in pins}
    b={x['id']:x for x in other}
    if bindings is None:
        names={x['name']:x['id'] for x in other}
        check(len(names)==len(a) and all(names) and {x['name'] for x in pins}==set(names),
              'supply an explicit one-to-one input mapping')
        mapping={x['id']:names[x['name']] for x in pins}
    else:
        mapping={x.left:x.right for x in bindings}
        check(len(bindings)==len(a)==len(mapping) and set(mapping)==set(a) and set(mapping.values())==set(b),
              'map every input exactly once')
    matched=[dict(left_pin=x,right_pin=b[mapping[x['id']]]) for x in pins]
    def expand(table,fields):
        return {(tuple(row['inputs'][f['alias']] for f in fields),row['previous']):row['expected']
                for row in table['vectors']}
    lhs=expand(left,pins)
    rhs=expand(right,[x['right_pin'] for x in matched])
    differences=[]
    enabled=disabled=total=0
    previous=[False,True] if left['feedback'] or right['feedback'] else [None]
    for bits in sorted({bits for bits,_ in lhs}):
        for prior in previous:
            x=lhs[bits,prior if left['feedback'] else None]
            y=rhs[bits,prior if right['feedback'] else None]
            total+=1
            if x==y:continue
            enabled+=int(y)
            disabled+=int(not y)
            differences.append(dict(inputs=dict(zip((f['alias'] for f in pins),bits)),previous=prior,left=x,right=y))
    return dict(mapping=matched,left_output=left['output_pin'],right_output=right['output_pin'],
                equal_in_table=not differences,cases=total,differing=len(differences),
                false_to_true=enabled,true_to_false=disabled,differences=differences,
                scope='Only supported BOOL tables, same previous output for self-hold, neutral for memoryless logic. Input aliases refer to the left program. No timing or runtime execution.')
