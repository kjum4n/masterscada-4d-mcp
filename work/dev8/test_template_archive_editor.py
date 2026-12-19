import sys,os,tempfile,shutil,json,asyncio
from pathlib import Path
if not __debug__:raise RuntimeError('Tests require assertions')
root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root/'work/dev8'),str(root/'outputs')]
import masterscada_mcp as ms
import client
s=ms.store
async def run(rev,archive):
    from datetime import datetime
    async with client.connect(profile='objects') as (_,call):
        batch=dict(name='MeterUnit',owner='Station',parameters=[
            dict(name='FlowRate',type='REAL',value=2.5),dict(name='Pressure',type='INT',value=10)],
            equipment=[dict(name='PumpA'),dict(name='PumpB',values=dict(Pressure=18))])
        plan=await call('native_object_plan',expected_revision=rev,batch=batch)
        installed=await call('native_object_apply',expected_revision=rev,batch=batch,plan_id=plan['plan_id'])
    base=installed['revision']
    parent=base
    template_id=installed['template']['id']
    ids=[x['id'] for x in installed['template']['parameters']]
    async with client.connect(profile='objects') as (_,call):
        query=dict(expected_revision=base,template_id=template_id)
        read=await call('native_template_archives',**query,ids=ids)
        def settings(result):return result['parameters']+result['instance_parameters']
        assert len(settings(read))==6
        print('PASS read six fields',[(p['enabled'],bool(p['template'])) for p in settings(read)],flush=True)
        def targets(result):return [dict(id=x['id'],expected_enabled=x['enabled'],expected_template=x['template'],
                                          enabled=True,template=archive) for x in result['parameters']]
        edit=dict(**query,targets=targets(read))
        preview=await call('native_template_archive_plan',**edit)
        assert not preview['saved'] and preview['changes']
        await call('native_template_archive_apply',**edit,plan_id='incorrect',error='plan mismatch')
        written=await call('native_template_archive_apply',**edit,plan_id=preview['plan_id'])
        assert written['saved'] and written['changes']==preview['changes']
        base=written['revision']
        query.update(expected_revision=base)
        opened=await call('native_template_archives',**query,ids=ids)
        assert settings(opened)==settings(written) and all(x['enabled'] and x['template']==archive for x in settings(opened))
        again=await call('native_template_archive_plan',**query,targets=targets(opened))
        assert not again['changes'] and not again['saved']
        print('PASS six archive settings inherited after reopen, unchanged second plan',flush=True)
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
        assert saved['archiving_configured'] and all(x['archiving'] for x in saved['sources'])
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
        undo=dict(expected_revision=child,target_revision=base)
        token=await call('native_restore_plan',**undo)
        assert (await call('native_restore_apply',**undo,plan_id=token['plan_id']))['switched']
    async with client.connect(profile='objects') as (_,call):
        before=await call('native_object_library',expected_revision=base,template_id=installed['template']['id'])
        assert before['instances']==devices
        print('PASS restored station and parameters',flush=True)
        undo=dict(expected_revision=base,target_revision=parent)
        token=await call('native_restore_plan',**undo)
        assert (await call('native_restore_apply',**undo,plan_id=token['plan_id']))['switched']
        original=await call('native_template_archives',expected_revision=parent,template_id=template_id,ids=ids)
        assert settings(original)==settings(read)
        print('PASS restored all archive flags and references',flush=True)
from test_pen_editor import request
req=request()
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
            archive=next(x['id'] for x in verified['results'][4] if x['kind']=='archive')
            asyncio.run(run(rev,archive))
