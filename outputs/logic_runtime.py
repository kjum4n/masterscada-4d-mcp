"""Replay two small Boolean ST programs via an actual program-to-program pin link."""
if __package__:from . import logic_model as m
else:import logic_model as m
n=m.n
check=n.check

def recipe(data,frames):
    units,pins,_=m.index(data)
    programs=[u for u in units.values() if u['kind']!='FunctionBlockST']
    check(len(programs)==2 and all(u['kind']=='ProgramST' and u['editable'] for u in programs),'select two local ST programs and referenced FBs')
    check(1<=len(frames)<=16 and all(b.scan-a.scan>=8 for a,b in zip(frames,frames[1:])),'use 1..16 vectors separated by at least eight scans')
    details=m.diagnose(data)
    check(not details['errors'] and details['links'],'expected a valid direct interprogram link')
    links=details['links']
    first=units.get(links[0]['source_program'])
    second=units.get(links[0]['target_program'])
    check(first and second and first!=second and all(e['source_program']==first['id'] and e['target_program']==second['id'] for e in links),'expected a single source and sink')
    check(all(p['type']=='BOOL' and p['initial'] in ('True','False') for u in units.values() for p in u['pins']),'Boolean replay only')
    check(all(not p['providers'] for p in first['pins']) and all((p['access']=='Input')==(len(p['providers'])==1) for p in second['pins']),'no other providers or free sink inputs allowed')
    check(all(b['custom'] for u in programs for b in u['instances']) and not second['instances'],'only producer may call local project FBs')
    a=m.program(first,units);b=m.program(second,units)
    # Rebuild accepted tokens only. No arbitrary calls, arithmetic or external variables.
    for u in [a,b,*a.definitions]:
        check(not m.re.search(r'[+*/<>#\-]',u.body),'Boolean replay excludes arithmetic, comments and comparisons with ordering')
    source=m.st.normalise(a);sink=m.st.normalise(b)
    tags=source['variables']+[v for v in sink['variables'] if v['direction']=='output']
    keys=[p['name'].upper() for p in tags]+[a.name.upper(),b.name.upper(),'VECTORPROBE','LOGICBENCHLOCAL','SCANNO']
    check(len(set(keys))==len(keys),'ambiguous program or monitored signal name')
    inputs={p['name'] for p in first['pins'] if p['access']=='Input'}
    outputs={p['name'] for p in second['pins'] if p['access']=='Output'}
    allowed={v['name'] for v in tags}-inputs
    code=['ScanNo := ScanNo + 1;']
    for f in frames:
        check(set(f.inputs)==inputs and set(f.expect)<=allowed and set(f.expect)&outputs,'drive all source inputs and check at least one sink output')
        for k,v in f.inputs.items():code.append(f'IF ScanNo = {f.scan} THEN {k} := {str(v).upper()}; END_IF;')
    attrs=[dict(name=v['name'],type='BOOL',value=v['initial']) for v in tags]+[dict(name='ScanNo',type='INT',value='0')]
    driver=dict(name='VectorProbe',variables=[dict(name=p['name'],direction='output',type=p['type'],initial=p['value'])
                for p in attrs if p['name'] in inputs or p['name']=='ScanNo'],blocks=[],definitions=[],body='\n'.join(code))
    sink['feeds']=[dict(input=pins[e['target']][1]['name'],program=a.name,output=pins[e['source']][1]['name']) for e in links]
    steps=[dict(op='isolate_example'),dict(op='object',name='LogicBenchLocal',parent=[],parameters=attrs)]
    for unit in [driver,source,sink]:steps.append(dict(op='structured',parent=['LogicBenchLocal'],unit=unit))
    def judge(rows):
        scans={r['ScanNo']:r for r in rows if type(r.get('ScanNo')) is int}
        checks=[]
        for f in frames:
            s=f.scan+5
            row=scans.get(s,{})
            for key,expected in {**f.inputs,**f.expect}.items():
                checks.append(dict(scan=s,signal=key,expected=expected,actual=row.get(key),passed=row.get(key) is expected))
        return dict(passed=bool(checks) and all(c['passed'] for c in checks),passed_count=sum(c['passed'] for c in checks),
                    checks=checks,vectors=len(frames),links=links)
    return dict(steps=steps),judge

def test(data,frames):
    check(n.os.environ.get('MS4D_TRUSTED_TEST_HOST')=='1','Runtime disabled')
    req,judge=recipe(data,frames)
    return run(req,judge,frames[-1].scan,'isolated Boolean ST replay in Examples')

def run(req,judge,last,scope):
    check(n.os.environ.get('MS4D_TRUSTED_TEST_HOST')=='1','Runtime disabled')
    source,base=n.store.checked('baseline')
    with n.store.stage_from(source,base['sha256']) as stage:
        created=n.store.invoke(stage.name,'apply',req)
        check(len(created['results'])==len(req['steps']) and all(
            (len(row['added'])==len(step['bindings']) if step['op']=='bind' else row['created'])
            for row,step in zip(created['results'][1:],req['steps'][1:])),'fresh replay object and programs required')
        saved=n.store.invoke(stage.name,'verify',req)
        check(not saved['changed'],'replay readback')
        folder=n.st.build(n.store,stage)
        outputs=[[p['id'],p['name'],p['type']] for p in saved['results'][1]['parameters']]
        result=n.demo_bench.run(n.store,folder,outputs,{'finish':[0,last+12]}, {},judge=judge)
        return dict(scope=scope,source_project_executed=False,compiled=True,plc_connections=0,**result)
