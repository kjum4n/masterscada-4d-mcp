"""Closed replay shapes with generated pin names and deterministic input stimuli."""
if __package__:from . import native_program as n
else:import native_program as n
check=n.check
P='MasterSCADA.Program.'

def stateful(d):
    nodes=d['nodes']
    check(len(nodes)==3 and all(x['kind']==P+'POUTypeUsage' and x['template']!=x['reference'] for x in nodes),'expected timer, edge and counter')
    def find(types):
        seq=[b for b in nodes if b['type'] in types]
        check(len(seq)==1,'timer, CTU and edge detector required')
        return seq[0]
    tm=find(('TON','TOF','TP'));ct=find(('CTU',));tr=find(('R_TRIG','F_TRIG'))
    def ports(x):
        u={p['port']['name']:p for p in x['ports']}
        check(u['En']['free'] and u['En']['value']=='True','enable must be true')
        return u
    tp,cp,ep=map(ports,(tm,ct,tr))
    check(tp['PT']['field']=='pt' and cp['PV']['field']=='pv','local PT and PV required')
    ms=int(tp['PT']['value'][2:-2]);pv=int(cp['PV']['value'])
    check(100<=ms<=800 and 1<=pv<=3,'replay supports PT 100..800 ms and PV 1..3')
    wires=d['edges']
    check(len(wires)==8 and all(e['source'] and e['target'] and not e['modifier'] for e in wires),'expected eight plain wires')
    pins={p['id']:p for p in d['pins']}
    def port(u,key):return u[key]['port']['id']
    def incoming(u,key):
        matches=[e['source']['id'] for e in wires if e['target']['id']==port(u,key)]
        check(len(matches)==1,'missing input')
        return matches[0]
    start=incoming(tp,'IN');reset=incoming(cp,'R')
    check(start==incoming(ep,'CLK') and start!=reset and incoming(cp,'CU')==port(ep,'Q'),'pulse and count topology')
    check(all(k in pins and pins[k]['type']=='BOOL' and pins[k]['access']=='Input' for k in (start,reset)),'local input required')
    outputs={}
    for u,key,name in [(tp,'Q','Delayed'),(ep,'Q','PulseQ'),(cp,'Q','Reached'),(cp,'CV','CountValue')]:
        to=[e['target']['id'] for e in wires if e['source']['id']==port(u,key) and e['target']['id'] in pins]
        check(len(to)==1 and pins[to[0]]['access']=='Output' and pins[to[0]]['type']==('INT' if key=='CV' else 'BOOL'),'unexpected output')
        outputs[to[0]]=name
    check(len(outputs)==4,'duplicate output')
    slots={start:'SignalA',reset:'ResetB',**outputs}
    blocks=[]
    for node,name,kwargs in [(tr,'EdgeUnit',{}),(tm,'DelayUnit',dict(pt_ms=ms)),(ct,'CountUnit',dict(pv=pv))]:
        for p in node['ports']:slots[p['port']['id']]=name+'.'+p['port']['name']
        blocks.append(dict(name=name,type=node['type'],x=int(node['x']),y=int(node['y']),**kwargs))
    paths=[dict(source=slots[e['source']['id']],target=slots[e['target']['id']]) for e in wires]
    spec=n.dg.Spec(owner='StateBench',name='EventCheck',language='FBD',blocks=blocks,wires=paths,
                   inputs=['SignalA','ResetB'],outputs=list(outputs.values()))
    rising=[30,54,78];falling=[42,66,90]
    frames=[n.st.Frame(scan=s,inputs={'SignalA':s in rising}) for s in sorted(rising+falling)]
    frames.extend([n.st.Frame(scan=104,inputs={'ResetB':True}),n.st.Frame(scan=110,expect={'CountValue':0})])
    def judge(rows):
        scans={r['ScanNo']:r for r in rows if type(r.get('ScanNo')) is int}
        checks=[]
        def test(key,expected,value):
            checks.append(dict(signal=key,expected=expected,actual=value,passed=expected==value))
        def at(i,k):return scans.get(i,{}).get(k)
        observed=sorted(i for i in scans if 25<=i<=110)
        def edges(key,value):
            return [i for i in observed if at(i,key) is value and at(i-1,key) is (not value)]
        test('Input rising',rising,edges('SignalA',True))
        test('Input falling',falling,edges('SignalA',False))
        test('Reset',[104],edges('ResetB',True))
        pulse=rising if tr['type']=='R_TRIG' else falling
        test('Trigger scans',pulse,[i for i in observed if at(i,'PulseQ') is True])
        test('One scan', [False]*6,[at(i+delta,'PulseQ') for i in pulse for delta in (-1,1)])
        # Use plateaus after each edge and verify a final reset.
        points=[27,35,47,59,71,83,95,110]
        counts=[sum(e<=s for e in pulse) if s<104 else 0 for s in points]
        test('CTU CV',counts,[at(i,'CountValue') for i in points])
        test('CTU Q',[v>=pv for v in counts],[at(i,'Reached') for i in points])
        # Timers are observed at scan resolution on the host, not as hard real-time measurements.
        elapsed=[(at(i,'t')-at(i-5,'t'))/5 for i in observed if at(i,'t') is not None and at(i-5,'t') is not None]
        period=round(1000*sorted(elapsed)[len(elapsed)//2]) if elapsed else 0
        delays=[]
        on=edges('Delayed',True);off=edges('Delayed',False)
        if tm['type']=='TON':
            test('Immediate release',falling,off);src,dst=rising,on
        else:
            test('Immediate start',rising,on);src,dst=(falling if tm['type']=='TOF' else rising),off
        if 50<=period<=160 and len(dst)==3:delays=[b-a for a,b in zip(src,dst)]
        error=max(1,round(ms/max(1,period)*0.12))
        ok=len(delays)==3 and all(k>=1 and abs(k-ms/period)<=error for k in delays)
        checks.append(dict(signal='Timer delay',expected_ms=ms,observed_scans=delays,scan_ms=period,passed=ok))
        return dict(passed=all(c['passed'] for c in checks),passed_count=sum(c['passed'] for c in checks),
                    timer=tm['type'],trigger=tr['type'],counter='CTU',pt_ms=ms,pv=pv,checks=checks)
    return n.dg.recipe(spec,frames=frames),judge

def convert(d):
    check(len(d['nodes'])==2 and len(d['edges'])==3 and all(e['source'] and e['target'] and not e['modifier'] for e in d['edges']),'unsupported conversion')
    ops={x['type']:x for x in d['nodes']}
    check(set(ops)=={'MUL','LREAL_TO_LINT'} and all(x['kind']==P+'POUTypeUsage' and x['reference']==x['template'] for x in ops.values()),'expected MUL to LREAL_TO_LINT')
    a,b=[{p['port']['name']:p for p in ops[k]['ports']} for k in ('MUL','LREAL_TO_LINT')]
    check(all(p['En']['free'] and p['En']['value']=='True' for p in (a,b)) and a['IN2']['field']=='constant','conversion enables and factor')
    factor=int(a['IN2']['value'])
    edges={e['source']['id']:e['target'] for e in d['edges']}
    inputs=[p for p in d['pins'] if p['access']=='Input' and p['type']=='LREAL']
    check(len(inputs)==1 and edges.get(inputs[0]['id'])==a['IN1']['port'] and edges.get(a['Q']['port']['id'])==b['IN']['port']
          and edges.get(b['Q']['port']['id'],{}).get('type')=='SYSTEM_LINT_PARAM','unsupported conversion endpoints')
    attrs=[dict(name=k,type=v,value='0') for k,v in [('InputA','LREAL'),('OutputQ','LINT'),('ScanNo','INT')]]
    pins=[dict(name=p['name'],type=p['type'],initial='0',direction='output') for p in attrs if p['name']!='OutputQ']
    vectors=[(30,0),(50,8),(70,24),(90,4)]
    body=['ScanNo := ScanNo + 1;']+[f'IF ScanNo = {s} THEN InputA := {v}.0; END_IF;' for s,v in vectors]
    blocks=[dict(name=k,type=typ,x=int(ops[typ]['x']),y=int(ops[typ]['y']),constant=str(factor) if k=='FactorUnit' else None)
            for k,typ in [('FactorUnit','MUL'),('CastUnit','LREAL_TO_LINT')]]
    wires=[dict(source=s,target=t) for s,t in [('InputA','FactorUnit.IN1'),('FactorUnit.Q','CastUnit.IN'),('CastUnit.Q','OutputQ')]]
    graph=dict(language='FBD',name='ConvertTest',inputs=['InputA'],outputs=['OutputQ'],blocks=blocks,rungs=[],wires=wires)
    req=dict(steps=[dict(op='isolate_example'),dict(op='object',name='ConvertBench',parent=[],parameters=attrs),
           dict(op='structured',parent=['ConvertBench'],unit=dict(name='VectorDriver',variables=pins,body='\n'.join(body),blocks=[],definitions=[])),
           dict(op='graph',parent=['ConvertBench'],graph=graph)])
    def judge(rows):
        scans={r['ScanNo']:r for r in rows if type(r.get('ScanNo')) is int}
        checks=[]
        for s,v in vectors:
            r=scans.get(s+10,{})
            checks.append(dict(scan=s+10,input=r.get('InputA'),expected=v*factor,actual=r.get('OutputQ'),
                               passed=r.get('InputA')==v and r.get('OutputQ')==v*factor))
        return dict(checks=checks,passed_count=sum(c['passed'] for c in checks),passed=all(c['passed'] for c in checks))
    return req,judge
