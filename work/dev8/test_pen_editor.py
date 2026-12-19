"""Opt-in SDK integration test. Needs setup.ps1 and a checked Examples baseline. No Runtime."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import pen_preview as preview
d=preview.d
n,store=d.n,d.store

def request(analog=False):
    cfg=dict(screen=dict(fill='#FFF3F7F9'),graphic=dict(font_size=16),
             trend=dict(ticks=6,axis_width=2),journal=dict(show_legend=True,show_toolbar=True),
             archive=dict(deadband=1.5,min_ms=1000,max_ms=240000),
             alarm=dict(message='Bench threshold',severity=4))
    scale=dict(scaling=True,raw_min=0,raw_max=10000,scaled_min=0,scaled_max=1200)
    req=d.fixture(cfg,scale)
    steps={x['op']:x for x in req['steps']}
    steps['design_test']['design']['seed_pens']=True
    steps['design_test']['design']['seed_analog']=analog
    program=steps['structured']['unit']
    typ='REAL' if analog else 'BOOL'
    for name in (['Mirror'] if analog else ['Low','Mid']):
        steps['object']['parameters'].append(dict(name=name,type=typ,value='0' if analog else 'False'))
        program['variables'].append(dict(name=name,direction='output',type=typ,initial='0' if analog else 'False'))
    program['body']+='\nMirror := Level;' if analog else '\nLow := Level < 200.0;\nMid := Level >= 400.0;'
    return req

def main():
    if not __debug__:raise RuntimeError('Run without -O')
    analog='--analog' in sys.argv
    with store.editor_lock():
        baseline,receipt=store.checked('baseline')
        n.root.mkdir(exist_ok=True)
        store.local(n.root,directory=True)
        pointer=n.root/'active.json'
        def active():return store.local(pointer).read_bytes() if pointer.exists() else None
        head=active()
        with store.stage_from(baseline,receipt['sha256']) as stage:
            req=request(analog)
            store.invoke(stage.name,'apply',req)
            verify=store.invoke(stage.name,'verify',req)
            assert not verify['changed']
            trend=next(x['id'] for x in verify['results'][4] if x['kind']=='trend')
            folder=stage/'Examples'
            before=n.manifest(folder)
            with n.scratch(folder,before) as job:
                def call(**args):return store.invoke(job,'native',dict(job=job,design=args))
                rows=call(items=[],trend_id=trend)
                snapshot=preview.Snapshot.model_validate(dict(revision=job,trend=trend,items=d.detail(rows)))
                sources=[x['after']['source_id'] for x in rows]
                assert len(set(sources))==len(rows)==3
                patches=[preview.Patch(id=x['id'],fields=dict(source_id=v)) for x,v in zip(rows,sources[1:]+sources[:1])]
                patches[0].fields['visible']=False
                if analog:patches[1].fields.update(min_y=-30,max_y=200,autoscale=False,unit='mm',thickness=2)
                result=preview.preview(job,trend,patches,snapshot)
                assert result['valid'] and result['confirmations']==['allow_rebind']
                batch=result['batch']
                batch['allow_rebind']=True
                checked=d.validate(d.Batch(**batch))
                changed=call(**checked)
                diff=d.audit(checked['items'],changed)
                assert len(diff)==(8 if analog else 4) and diff==[dict(x,kind='pen') for x in result['changes']]
                assert sum(x['field']=='source_id' for x in diff)==3
                if analog:
                    assert changed[1]['after']['min_y']==-30 and changed[1]['after']['max_y']==200
                    assert changed[1]['after']['autoscale'] is False and changed[1]['after']['unit']=='mm'
                print('Verified changes',len(diff),flush=True)
                reopened=call(items=[],trend_id=trend)
                assert reopened==[dict(x,before=x['after']) for x in changed]
                last=reopened[-1]
                for action in ('remove','append'):
                    spec=preview.Resize(action=action,trend=trend,source=last['after']['source_id'],
                                        pen=last['id'] if action=='remove' else None)
                    result=store.invoke(job,'native',dict(job=job,pen_change=spec.model_dump()))
                    confirmed=call(items=[],trend_id=trend)
                    preview.verify_size(spec,result,confirmed)
                    assert confirmed[:2]==reopened[:2]
                assert confirmed[-1]['after']==last['after']
            assert not (n.root/job).exists() and before==n.manifest(folder)
        assert head==active() and store.digest(baseline)==receipt['sha256']
    print('analog' if analog else 'discrete','PASS native SDK, three pen inputs, remove, append, save, reopen, discard, unchanged baseline and active pointer')

if __name__=='__main__':main()
