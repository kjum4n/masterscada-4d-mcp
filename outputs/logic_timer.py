"""Replay a declared IEC timer, using only its kind and literal preset."""
import re
if __package__:from . import logic_runtime as r
else:import logic_runtime as r
n=r.n
check=r.check

def timer(u,decl):
    check(u['kind']=='FunctionBlockST' and u['editable'] and u['body'],'local ST block required')
    inst=next((x for x in u['instances'] if x['id']==decl),None)
    check(inst and not inst['custom'] and inst['type'] in ('TON','TOF','TP'),'select a standard timer declaration')
    r.m.existing.analyse(u,{})
    # A literal PT and one simple IN operand only. No evaluation of user code.
    name=r.m.st.identifier(inst['name'])
    args=re.findall(r'(?<!\w)'+re.escape(name)+r'\s*\(([^()]*)\)\s*;',u['body'])
    check(len(args)==1,'expected a simple timer call')
    pair=args[0].split(',')
    check(len(pair)==2,'expected exactly IN and PT')
    in_arg=next((s for s in pair if re.fullmatch(r'\s*IN\s*:=\s*\w+\s*',s)),None)
    preset=next((s for s in pair if re.fullmatch(r'\s*PT\s*:=\s*T#\d{1,7}(?:ms|s)\s*',s)),None)
    check(in_arg and preset,'expected IN and literal PT')
    literal=preset.split('#')[1].strip()
    ms=int(literal[:-2]) if literal.endswith('ms') else int(literal[:-1])*1000
    check(300<=ms<=2500,'timer replay supports 300..2500 ms')
    return inst['type'],ms

def recipe(kind,ms):
    check(kind in ('TON','TOF','TP') and type(ms)==int and 300<=ms<=2500,'unsupported timer probe')
    body=('ScanNo := ScanNo + 1;\nPulseIn := (ScanNo >= 30) AND (ScanNo < 70);\n'
          f'DelayInstance(IN := PulseIn, PT := T#{ms}ms);\nTimerOut := DelayInstance.Q;')
    variables=[dict(name=k,type='BOOL',direction='output',initial='False') for k in ('PulseIn','TimerOut')]
    variables.append(dict(name='ScanNo',direction='output',type='INT',initial='0'))
    program=dict(name='TimerProbe',variables=variables,body=body,definitions=[],
                 blocks=[dict(name='DelayInstance',type=kind)])
    attrs=[dict(name=p['name'],type=p['type'],value=p['initial']) for p in program['variables']]
    req=dict(steps=[dict(op='isolate_example'),dict(op='object',name='LogicBenchLocal',parent=[],parameters=attrs),
                    dict(op='structured',parent=['LogicBenchLocal'],unit=program)])
    def judge(rows):
        # First observation per scan, local monotonic time. This is not a
        # precision clock or a guarantee of an exact PLC task period.
        by={}
        for row in rows:
            if type(row.get('ScanNo')) is int:by.setdefault(row['ScanNo'],row)
        def edges(key):
            values=[v for k,v in sorted(by.items()) if 20<=k<=110 and type(v.get(key)) is bool]
            return [(b['ScanNo'],b['t'],b[key]) for a,b in zip(values,values[1:]) if a[key]!=b[key]]
        a,b=edges('PulseIn'),edges('TimerOut')
        sequence=all([x[2] for x in pair]==[True,False] for pair in (a,b))
        delay=None
        if sequence:
            t1,t2={'TON':(a[0],b[0]),'TOF':(a[1],b[1]),'TP':(b[0],b[1])}[kind]
            delay=round((t2[1]-t1[1])*1000)
        checks=[dict(signal='input',passed=[x[0] for x in a]==[30,70]),
                dict(signal='output',passed=sequence and (b[1][0]==70 if kind=='TON' else b[0][0]==30)),
                dict(signal='delay',expected=ms,actual=delay,passed=delay is not None and delay>0 and abs(delay-ms)<=220)]
        return dict(timer=kind,preset_ms=ms,observed_ms=delay,tolerance_ms=220,input_edges=a,output_edges=b,
                    checks=checks,passed_count=sum(c['passed'] for c in checks),passed=all(c['passed'] for c in checks))
    return req,judge

def test(u,decl):
    req,judge=recipe(*timer(u,decl))
    return r.run(req,judge,103,'isolated timer only, generated pulse and loopback sampling')
