"""Isolated test recipes derived only from supported editor graph shapes."""
if __package__:from . import native_program as n
else:import native_program as n
check=n.check
P='MasterSCADA.Program.'

def arithmetic(d):
    check(1<=len(d['nodes'])<=12 and len(d['edges'])==len(d['nodes'])+1,'expected one arithmetic chain')
    chain={}
    for node in d['nodes']:
        check(node['kind']==P+'POUTypeUsage' and node['type'] in ('DIV','MUL','ADD','SUB') and
              node.get('reference')==node.get('template'),'unsupported FBD')
        ports={p['port']['name']:p for p in node['ports']}
        check(set(ports)=={'En','EnO','IN1','IN2','Q'} and ports['En']['value']=='True' and ports['En']['free'] and
              ports['IN2']['field']=='constant' and ports['IN1']['value'] is None,'expected one positive constant')
        k=int(ports['IN2']['value'])
        check(1<=k<=600000,'constant range')
        chain[ports['IN1']['port']['id']]=(node['type'],k,ports['Q']['port']['id'])
    check(all(e['source'] and e['target'] and not e['modifier'] for e in d['edges']),'unsupported wires')
    by={e['source']['id']:e['target'] for e in d['edges']}
    first=[e['source'] for e in d['edges'] if e['source'].get('type') in ('SYSTEM_LINT_PARAM','LINT')]
    check(len(first)==1 and len(by)==len(d['edges']),'one LINT input required')
    here=first[0]['id']
    ops=[]
    while here in by and by[here]['id'] in chain:
        op,k,here=chain.pop(by[here]['id'])
        ops.append((op,k))
    end=by.get(here,{})
    check(len(ops)==len(d['nodes']) and end.get('id') in {p['id'] for p in d['pins']} and end['type']=='LREAL' and end['access']=='Output','expected chain ending in LREAL')
    attrs=[dict(name=name,type=typ,value='0') for name,typ in [('InputA','LINT'),('OutputQ','LREAL'),('ScanNo','INT')]]
    out=[dict(name=x['name'],type=x['type'],direction='output',initial='0') for x in attrs if x['name']!='OutputQ']
    vectors=[(30,0),(50,8000),(70,24000),(90,4000)]
    if len(ops)==1 and ops[0][0]=='DIV' and any(v%ops[0][1] for _,v in vectors):
        vectors=[(s,v*ops[0][1]//1000) for s,v in vectors]
    def calc(v):
        for op,k in ops:
            check(op!='DIV' or v%k==0,'fractional division outside replay scope')
            v={'DIV':v//k,'ADD':v+k,'SUB':v-k,'MUL':v*k}[op]
            check(abs(v)<2**53,'unsafe test magnitude')
        return v
    expected={s+10:(v,calc(v)) for s,v in vectors}
    body=['ScanNo := ScanNo + 1;']+[f'IF ScanNo = {s} THEN InputA := {v}; END_IF;' for s,v in vectors]
    blocks=[];wires=[];src='InputA'
    for i,(op,k) in enumerate(ops):
        name='Calc'+str(i)
        blocks.append(dict(name=name,type=op,x=280+i*340,y=290,constant=str(k)))
        wires.append(dict(source=src,target=name+'.IN1'))
        src=name+'.Q'
    wires.append(dict(source=src,target='OutputQ'))
    steps=[dict(op='isolate_example'),dict(op='object',name='ReplayBench',parent=[],parameters=attrs),
           dict(op='structured',parent=['ReplayBench'],unit=dict(name='VectorDriver',variables=out,body='\n'.join(body),blocks=[],definitions=[])),
           dict(op='graph',parent=['ReplayBench'],graph=dict(language='FBD',name='MathTest',inputs=['InputA'],outputs=['OutputQ'],
                blocks=blocks,rungs=[],wires=wires))]
    def judge(rows):
        scans={r['ScanNo']:r for r in rows if type(r.get('ScanNo')) is int}
        checks=[]
        for scan,(v,want) in expected.items():
            row=scans.get(scan,{})
            a=row.get('InputA');q=row.get('OutputQ')
            ok=type(a) in (int,float) and a==v and type(q) in (int,float) and q==want
            checks.append(dict(scan=scan,input=a,expected_input=v,expected=want,actual=q,passed=ok))
        return dict(checks=checks,passed_count=sum(x['passed'] for x in checks),passed=all(x['passed'] for x in checks),order=ops)
    return dict(steps=steps),judge

def ladder(d):
    check(len(d['nodes'])==1 and not d['edges'] and d['nodes'][0]['kind']==P+'PowerLine','one contact line required')
    parts=d['nodes'][0]['children'] or []
    check(2<=len(parts)<=17,'expected contacts and a coil')
    pins={p['id']:p for p in d['pins']}
    inputs=sorted(k for k,p in pins.items() if p['access']=='Input' and p['type']=='BOOL' and p.get('key')!='En')
    check(1<=len(inputs)<=2,'one or two BOOL inputs required')
    names=dict(zip(inputs,['InputA','InputB']))
    for item in parts:
        check(item['kind']==P+'PowerBranch' or item['value'] in ('None','Inverse'),'unsupported modifier')
    coil=parts[-1]
    pin=pins.get(coil['reference'],{})
    check(coil['kind']==P+'Coil' and pin.get('access')=='Output' and pin.get('type')=='BOOL','local BOOL output required')
    contacts=[]
    def contact(x):
        check(x['kind']==P+'Contact' and x['reference'] in names and x['value'] in ('None','Inverse'),'expected supported contact')
        return dict(variable=names[x['reference']],mode=x['value'])
    for x in parts[:-1]:
        if x['kind']==P+'PowerBranch':
            arms=x['children'] or []
            check(2<=len(arms)<=8 and all(a['kind']==P+'PowerLine' and 1<=len(a['children'])<=16 for a in arms),'unsupported parallel branch')
            contacts.append(dict(branches=[[contact(c) for c in a['children']] for a in arms]))
        else:contacts.append(contact(x))
    spec=n.dg.Spec(language='LAD',owner='ContactBench',name='LadderTest',inputs=list(names.values()),outputs=['OutputQ'],
                   rungs=[dict(parts=contacts,coil='OutputQ',mode=coil['value'])])
    frames=[]
    for i in range(4):
        values={v:bool(i&(1<<j)) for j,v in enumerate(names.values())}
        def closed(c):return values[c['variable']]^(c['mode']=='Inverse')
        q=all(any(all(closed(c) for c in arm) for arm in part['branches']) if 'branches' in part else closed(part)
              for part in contacts)^(coil['value']=='Inverse')
        frames.extend([n.st.Frame(scan=30+i*20,inputs=values),n.st.Frame(scan=40+i*20,expect={'OutputQ':q})])
    def judge(rows):
        result=n.dg.evaluate(spec,frames,rows)
        result.update(inputs=names,contacts=contacts,vectors=[f.inputs for f in frames[::2]])
        return result
    return n.dg.recipe(spec,frames=frames),judge
