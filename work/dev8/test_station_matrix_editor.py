import sys,os,tempfile,shutil,json,asyncio
from pathlib import Path
if not __debug__:raise RuntimeError('Tests require assertions')
root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root/'work/dev8'),str(root/'outputs')]
import masterscada_mcp as ms
import client
s=ms.store
async def run(rev):
    from datetime import datetime
    async with client.connect(profile='objects') as (_,call):
        panel=dict(name='Overview',title='Pumps',value='Pressure',status='Running',unit='bar',columns=2)
        batch=dict(name='MeterUnit',owner='Station',screen=panel,parameters=[dict(name='Running',type='BOOL',value=False),
            dict(name='FlowRate',type='REAL',value=2.5),dict(name='Pressure',type='INT',value=10)],
            equipment=[dict(name='PumpA'),dict(name='PumpB',values=dict(Pressure=18))])
        plan=await call('native_object_plan',expected_revision=rev,batch=batch)
        installed=await call('native_object_apply',expected_revision=rev,batch=batch,plan_id=plan['plan_id'])
        query=dict(owner='Station',screen=panel,instance_ids=[r['id'] for r in installed['instances']])
        view=await call('native_equipment_screen',expected_revision=installed['revision'],template_id=installed['template']['id'],query=query)
        screen=view['panel']['screen']['id']
    base=installed['revision']
    devices=installed['instances']
    measures=[dict(label='Volume',unit='m3',op='flow',method='linear',per='hour',max_gap_seconds=60),
              dict(label='Pressure',unit='bar',op='mean')]
    rows=[]
    for item in devices:
        fields={p['name']:p['id'] for p in item['parameters']}
        rows.append(dict(group='Line',name=item['name'],ids=[fields[k] for k in ('FlowRate','Pressure')]))
    table=dict(name='PumpDaily',title='Daily totals',measures=measures,rows=rows)
    zone=int(datetime.now().astimezone().utcoffset().total_seconds()//60)
    form=dict(table=table,period=dict(kind='day',date='2024-01-01',offset_minutes=zone))
    args=dict(form=form,anchor=devices[0]['parent'],expected_revision=base,source_mode='object_signals')
    async with client.connect(profile='reports') as (_,call):
        proposal=await call('native_matrix_plan',**args)
        assert proposal['verified'] and proposal['action']=='create' and not proposal['saved']
        print('PASS direct matrix SDK preview, archive states',[r['archiving'] for r in proposal['sources']],flush=True)
        await call('native_matrix_apply',**dict(args,source_mode='archive_columns'),plan_id=proposal['plan_id'],error='plan mismatch')
        saved=await call('native_matrix_apply',**args,plan_id=proposal['plan_id'])
        assert saved['saved'] and saved['verified'] and saved['parameters']==[k for row in rows for k in row['ids']]
        assert [r['owner'] for r in saved['sources']]==[r['id'] for r in devices for _ in measures]
        child=saved['revision']
        args.update(expected_revision=child)
        opened=await call('native_matrix_read',**args)
        assert opened['sources']==saved['sources'] and opened['action']=='unchanged'
        unchanged=await call('native_matrix_apply',**args,plan_id=opened['plan_id'])
        assert not unchanged['saved'] and unchanged['revision']==child
        expected=[dict(column=r['column'],signal=r['id'],**(dict(op='flow',method='linear',per='hour')
                    if r['name']=='FlowRate' else dict(op='mean'))) for r in opened['sources']]
        audit=await call('native_report_processing_check',expected_revision=child,report=opened['report'],expected=expected)
        assert audit['passed'],audit
        print('PASS original parameter IDs, four bindings, two integrals, two means, no-op',flush=True)
        routes=await call('native_screen_bindings',expected_revision=child,screen=screen)
        spec=dict(expected_revision=child,screen=screen,report=opened['report'])
        inventory=await call('native_screen_report_check',**spec)
        print('Screen/report signals',inventory['counts'],flush=True)
        assert inventory['counts']==dict(displayed=2,not_displayed=2) and inventory['passed'] is None
        pairs=[]
        for obj in devices:
            signal=next(r['id'] for r in obj['parameters'] if r['name']=='Pressure')
            col=next(c for c in inventory['columns'] if c['signal']==signal)
            edge=next(r for r in routes['items'] if r.get('signal')==signal and r['direction']=='display')
            pairs.append(dict(widget=edge['widget'],terminal=edge['terminal'],signal=signal,source=col['source'],column=col['column']))
        assert (await call('native_screen_report_check',**spec,expected=pairs))['passed']
        wrong=[dict(pairs[0],widget=pairs[1]['widget'],terminal=pairs[1]['terminal'])]
        check=await call('native_screen_report_check',**spec,expected=wrong)
        assert not check['passed'] and check['checked'][0]['issues']==['wrong_display_signal']
        print('PASS two exact HMI/report Pressure bindings, swapped pump rejected',flush=True)
        undo=dict(expected_revision=child,target_revision=base)
        token=await call('native_restore_plan',**undo)
        assert (await call('native_restore_apply',**undo,plan_id=token['plan_id']))['switched']
    async with client.connect(profile='objects') as (_,call):
        before=await call('native_object_library',expected_revision=base,template_id=installed['template']['id'])
        assert before['instances']==devices
        print('PASS restored station and parameters',flush=True)
_,steps=ms.scenario_steps('station')
req=dict(steps=[ms.clean_step(x) for x in steps])
with s.editor_lock():
    src,base=s.checked('baseline')
    with s.stage_from(src,base['sha256']) as stage:
        s.invoke(stage.name,'apply',req)
        verified=s.invoke(stage.name,'verify',req)
        assert not verified['changed']
        with tempfile.TemporaryDirectory(dir=s.lab/'jobs') as tmp:
            dest=Path(tmp).resolve()
            (dest/'outputs').mkdir()
            for f in (root/'outputs').glob('*.py'):
                assert f.resolve()==f and f.stat().st_nlink==1
                shutil.copyfile(f,dest/'outputs'/f.name)
            client.entry=dest/'outputs/masterscada_mcp.py'
            lab=dest/'work/dev8/lab'
            shutil.copytree(s.lab/'bin',lab/'bin')
            shutil.copytree(s.lab/'Configs',lab/'Configs')
            (lab/'user').mkdir()
            (lab/'jobs').mkdir()
            (lab/'current.txt').write_text('baseline')
            rev=stage.name
            folder=lab/'native'/rev/'Examples'
            shutil.copytree(stage/'Examples',folder)
            receipt=json.dumps(dict(revision=rev,files={x:s.sha(stage/'Examples'/x) for x in s.FILES},parent=None,rows=[]))
            for name in (rev+'.json','active.json'):(lab/'native'/name).write_text(receipt)
            asyncio.run(run(rev))
