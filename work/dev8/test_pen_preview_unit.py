"""Offline pen previews over real stdio. Transaction fixture replaces only the editor serialization."""
from pathlib import Path
import sys,json,asyncio,tempfile
from unittest.mock import patch
from client import connect
from smoke import verify_tools
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import pen_preview as preview
d=preview.d
rev='a'*32

def row(i):
    return dict(id=i,kind='pen',scope='library',path=[i,6,7,8,9],
                values=dict(visible=True,source_id=30+i,min_y=0,max_y=100,autoscale=True,color='#FF333333'),
                editable=['source_id','visible','min_y','max_y','autoscale'],locked=['color'],links=[])
snap=dict(revision=rev,trend=8,items=[row(i) for i in [1,2,3]])
def edit(i,**fields):return dict(id=i,fields=fields)
cycle=[edit(1,source_id=32),edit(2,source_id=33),edit(3,source_id=31)]
def check_size():
    from copy import deepcopy
    add=preview.Resize(action='append',trend=8,source=33)
    remove=preview.Resize(action='remove',trend=8,source=33,pen=3)
    items=[dict(row(i),scope='project',after=dict(source_id=30+i)) for i in [1,2,3]]
    current=dict(before=items[:2],after=items,id=3)
    assert preview.verify_size(add,current,items)==items[2]
    assert preview.verify_size(remove,dict(before=items,after=items[:2],id=3),items[:2])==items[2]
    altered=deepcopy(items)
    altered[0]['links']=['other']
    for op,result,read in [
        (add,current,altered),(add,dict(current,after=altered),altered),(add,dict(current,id=4),items),
        (add,dict(current,before=[]),items),(remove,dict(before=items,after=items[1:],id=1),items[1:])]:
        try:preview.verify_size(op,result,read)
        except d.p.ToolError:pass
        else:raise AssertionError('pen list change accepted')
check_size()
async def main():
    async with connect() as (s,c):
        verify_tools((await s.list_tools()).tools)
        async def call(edits,**kw):
            return await c('native_pen_preview',expected_revision=rev,trend=8,snapshot=snap,edits=edits,**kw)
        result=await call(cycle)
        assert result['source']=='snapshot' and result['valid'] and len(result['changes'])==3
        assert result['confirmations']==['allow_library','allow_rebind']
        batch=result['batch']
        assert not batch['allow_library'] and not batch['allow_rebind'] and 'plan_id' not in result
        assert not (await call([edit(1,source_id=31)]))['batch']
        res=await call([edit(1,min_y=101,color='#ffffff'),edit(2,source_id=77),
            dict(edit(3,visible=False),expected=dict(visible=1))])
        assert not res['batch'] and not res['changes'] and not res['valid']
        assert {x['code'] for x in res['errors']}=={'locked','invalid_range','not_a_permutation','unexpected_before'}
        res=await call([edit(1,min_y=3,visible=False),edit(2,visible=False),edit(3,visible=False)])
        assert {x['code'] for x in res['warnings']}=={'automatic_scale_enabled','all_pens_hidden'}
        assert not (await call([edit(1,visible=False),edit(4,visible=True)]))['batch']
        await call([edit(1,visible=True)]*2,error='duplicate or invalid')
        await c('native_pen_preview',expected_revision='b'*32,trend=8,snapshot=snap,edits=cycle,error='snapshot revision')
        await c('native_pen_resize_plan',expected_revision=rev,change=dict(action='remove',source=32,trend=8),error='final pen ID')
        await c('native_pen_resize_apply',expected_revision=rev,change=dict(action='append',source=32,trend=8,pen=2),
                plan_id='x',error='final pen ID')
        return batch

batch=asyncio.run(main())
batch.update(allow_rebind=True,allow_library=True)
spec=d.Batch(**batch)
n,store=d.n,d.store
def meta(version):
    return ('<Project><ProjectName>Bench</ProjectName><ProjectGuid>fixture</ProjectGuid><ProjectVersion>'
            +str(version)+'</ProjectVersion><StoreTypeName>FirebirdStore</StoreTypeName><TypeName>MasterSCADA.Project.HMI</TypeName>'
            '<ProjectConfiguration>MasterPLC</ProjectConfiguration></Project>')
with tempfile.TemporaryDirectory() as temp:
    lab=Path(temp).resolve()
    root=lab/'native'
    base=root/rev/'Bench'
    base.mkdir(parents=True)
    (lab/'jobs').mkdir()
    (lab/'current.txt').write_text('baseline')
    (base/'info.xml').write_text(meta(1))
    (base/'Bench.fdb').write_text(json.dumps(snap['items']))
    def editor(job,mode,req):
        folder=n.directory(job)
        file=folder/'Bench.fdb'
        rows=json.loads(file.read_bytes())
        result=[]
        for item,x in zip(req['design']['items'],rows,strict=True):
            assert item['id']==x['id']
            before=x['values'].copy()
            x['values'].update(item.get('fields',{}))
            result.append(dict(x,before=before,after=x['values'],consumers=[]))
        if any(r['before']!=r['after'] for r in result):
            (folder/'info.xml').write_text(meta(2))
            file.write_text(json.dumps(rows))
        return result
    with patch.object(store,'lab',lab),patch.object(n,'root',root),patch.object(store,'invoke',side_effect=editor):
        n.publish(rev,[])
        plan=d.operate(rev,batch=spec)
        assert not plan['saved'] and n.head()['revision']==rev
        before=set(root.iterdir())
        for failing,args in [('replace',{'side_effect':OSError('pointer busy')}),
                             ('fsync',{'side_effect':[None,OSError('receipt full')]})]:
            with patch.object(n.os,failing,**args):
                try:d.operate(rev,batch=spec,plan_id=plan['plan_id'])
                except OSError:pass
                else:raise AssertionError('simulated write failure accepted')
            assert n.head()['revision']==rev and set(root.iterdir())==before
        saved=d.operate(rev,batch=spec,plan_id=plan['plan_id'])
        new=saved['revision']
        assert new!=rev and saved['changes']==plan['changes']
        assert not d.operate(new,batch=spec)['changes']
        def refs(revision):
            return [x['values']['source_id'] for x in d.operate(revision,ids=[1,2,3])['items']]
        assert refs(new)==[32,33,31]
        summary=d.journal(new,1)
        assert summary['earlier']==rev and summary['entries'][0]['fields']=={'pen':{'source_id':3}}
        assert summary['entries'][0]['objects']==3 and summary['entries'][0]['changes']==3
        assert not d.journal(new)['entries'][1]['recorded']
        for bad in [dict(objects=0),dict(fields={'pen':{'invalid':1}}),dict(fields={'pen':{'visible':True}}),
                    dict(utc='bad'),dict(address='private'),dict(fields={'pen':{'visible':99}})]:
            h=n.head()
            h['design_summary'].update(bad)
            try:d.journal_entry(h)
            except d.p.ToolError:pass
            else:raise AssertionError('untrusted journal metadata accepted')
        d.w.switch(new,rev,d.w.switch(new,rev)['plan_id'])
        assert refs(rev)==[31,32,33] and len(d.journal(rev)['entries'])==1
        d.w.switch(rev,new,d.w.switch(rev,new)['plan_id'])
        assert refs(new)==[32,33,31]
        d.w.switch(new,rev,d.w.switch(new,rev)['plan_id'])
        replace=n.os.replace
        def late_failure(source,target):
            replace(source,target)
            raise InterruptedError('after commit')
        with patch.object(n.os,'replace',side_effect=late_failure):
            try:d.operate(rev,batch=spec,plan_id=plan['plan_id'])
            except InterruptedError:pass
            else:raise AssertionError('late interruption was swallowed')
        committed=n.head()['revision']
        assert committed not in (new,rev) and refs(committed)==[32,33,31] and not list(root.glob('*.tmp'))
        d.w.switch(committed,rev,d.w.switch(committed,rev)['plan_id'])
        assert refs(rev)==[31,32,33]
print('PASS pen preview stdio, conflicts, cyclic permutation, plan, no-op, undo, redo')
