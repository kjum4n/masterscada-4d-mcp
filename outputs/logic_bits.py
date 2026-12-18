"""Closed DWORD decoder replay. Only verified bit selections reach the fixture."""
import re
if __package__:from . import logic_runtime as runtime
else:import logic_runtime as runtime
m=runtime.m
n=m.n
check=n.check

def decoder(u):
    check(u['kind']=='FunctionBlockST' and u['editable'] and not u['instances'] and not u.get('locals') and
          not any(p['providers'] for p in u['pins']),'expected standalone local FB')
    inputs=[p for p in u['pins'] if p['access']=='Input']
    outputs=[p for p in u['pins'] if p['access']=='Output']
    check(len(inputs)==1 and inputs[0]['type']=='DWORD' and 1<=len(outputs)<=32 and
          all(p['type']=='BOOL' for p in outputs) and len(u['pins'])==1+len(outputs),'expected DWORD to BOOL decoder')
    key=m.st.identifier(inputs[0]['name'])
    names={m.st.identifier(p['name']) for p in outputs}
    check(len({s.upper() for s in names|{key}})==len(outputs)+1,'ambiguous decoder names')
    bits={}
    for stmt in (u['body'] or '').strip().split(';'):
        if not stmt.strip():continue
        found=re.fullmatch(r'\s*(\w+)\s*:=\s*(\w+)\s*\.\s*(\d{1,2})\s*',stmt)
        check(found and found[1] in names and found[2]==key and found[1] not in bits and int(found[3])<32,'unsupported bit assignment')
        bits[found[1]]=int(found[3])
    check(set(bits)==names,'missing assignments')
    return bits

def recipe(u,words):
    bits=decoder(u)
    check(1<=len(words)<=20 and all(type(v)==int and 0<=v<=4294967295 for v in words),'use 1..20 unsigned 32-bit values')
    def pin(name,t,d):return dict(name=name,type=t,direction=d,initial='False' if t=='BOOL' else '0')
    pins=[pin('SampleWord','DWORD','input')]
    vars=[pin('ScanNo','INT','output'),pin('PatternWord','DWORD','local')]
    lines=['ScanNo := ScanNo + 1;']
    for i,x in enumerate(words):
        lines.append(f'IF ScanNo = {25+12*i} THEN PatternWord := DWORD#{x}; END_IF;')
    lines.append('DecoderInstance(SampleWord := PatternWord);')
    body=[]
    for i,v in enumerate(bits.values()):
        pins.append(pin('Flag'+str(i),'BOOL','output'))
        vars.append(pin('Result'+str(i),'BOOL','output'))
        body.append(f'Flag{i} := SampleWord.{v};')
        lines.append(f'Result{i} := DecoderInstance.Flag{i};')
    fb=dict(name='WordDecoder',variables=pins,blocks=[],body='\n'.join(body))
    program=dict(name='DecoderProbe',variables=vars,blocks=[dict(name='DecoderInstance',type='WordDecoder')],
                 definitions=[fb],body='\n'.join(lines))
    attrs=[dict(name=p['name'],type=p['type'],value=p['initial']) for p in vars if p['direction']=='output']
    req=dict(steps=[dict(op='isolate_example'),dict(op='object',name='LogicBenchLocal',parent=[],parameters=attrs),
                    dict(op='structured',parent=['LogicBenchLocal'],unit=program)])
    def judge(rows):
        scans={r['ScanNo']:r for r in rows if type(r.get('ScanNo')) is int}
        checks=[]
        for i,x in enumerate(words):
            scan=30+12*i
            for j,(name,bit) in enumerate(bits.items()):
                expected=bool(x&(1<<bit));actual=scans.get(scan,{}).get('Result'+str(j))
                checks.append(dict(scan=scan,word=x,signal=name,bit=bit,expected=expected,actual=actual,passed=actual is expected))
        return dict(passed=all(c['passed'] for c in checks),passed_count=sum(c['passed'] for c in checks),checks=checks,vectors=len(words))
    return req,judge

def test(u,words):
    req,judge=recipe(u,words)
    return runtime.run(req,judge,25+12*(len(words)-1),'isolated DWORD decoder replay in Examples, generated names')
