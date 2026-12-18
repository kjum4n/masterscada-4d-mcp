"""One clean imitation build and run for a small set of verified native graph snapshots."""
if __package__:from . import native_program as n
else:import native_program as n

def test(diagrams):
    n.check(n.os.getenv('MS4D_TRUSTED_TEST_HOST')=='1','Runtime disabled')
    n.check(1<=len(diagrams)<=2,'maximum two test programs')
    jobs=[]
    steps=[dict(op='isolate_example')]
    for i,d in enumerate(diagrams):
        req,judge=n.fixture(d)
        owner='ReplayUnit'+str(i)
        names=[]
        start=len(steps)
        for step in req['steps'][1:]:
            if step['op']=='object':
                step['name']=owner
                names=[a['name'] for a in step['parameters']]
            else:step['parent']=[owner]
            steps.append(step)
        jobs.append((start,d['id'],names,judge))
    source,base=n.store.checked('baseline')
    with n.store.stage_from(source,base['sha256']) as stage:
        req=dict(steps=steps)
        created=n.store.invoke(stage.name,'apply',req)
        n.check(all(created['results'][i]['created'] for start,*_ in jobs for i in (start,start+2)),'fresh replay object required')
        saved=n.store.invoke(stage.name,'verify',req)
        n.check(not saved['changed'],'fixture readback failed')
        folder=n.st.build(n.store,stage)
        outputs=[]
        def alias(start,k):return k if start==1 else 'B'+k
        for start,program,names,judge in jobs:
            outputs.extend([[p['id'],alias(start,p['name']),p['type']] for p in saved['results'][start]['parameters']])
        def evaluate(rows):
            cases=[]
            for start,program,names,judge in jobs:
                subset=[dict({k:row.get(alias(start,k)) for k in names},t=row.get('t')) for row in rows]
                cases.append(dict(program=program,**judge(subset)))
            return dict(cases=cases,passed=all(c['passed'] for c in cases),passed_count=sum(c['passed_count'] for c in cases))
        result=n.demo_bench.run(n.store,folder,outputs,{'finish':[0,118]}, {},judge=evaluate)
        return dict(scope='isolated reconstruction in Examples',source_project_executed=False,
                    compiled=True,plc_connections=0,**result)
