"""Check equipment link plan and publication guards in isolation."""
import sys,asyncio
from contextlib import nullcontext
from unittest.mock import patch
from client import connect,entry
sys.path.insert(0,str(entry.parent))
import native_design as d

def reject(fn):
    try:fn()
    except d.p.ToolError:return
    raise AssertionError('expected refusal')

raw=[dict(source=5,target=6),dict(source=5,target=7)]
feeds=[d.InstanceFeed(**x) for x in raw]
rows=[dict(x,type='REAL',added=True,instance=i,field=8) for i,x in enumerate(raw,1)]
def answer(job,command,args):
    assert args['assets']['feeds']==raw and args['assets']['template']==3
    added=not args['assets']['verify_links']
    return dict(rows=[dict(x,added=added) for x in rows],changed=added)
with patch.object(d.store,'editor_lock',return_value=nullcontext()),patch.object(d.w,'active',return_value=dict(files={},rows=[])),\
     patch.object(d.n,'directory',return_value=None),patch.object(d.n,'scratch',return_value=nullcontext('new')),\
     patch.object(d.store,'invoke',side_effect=answer) as invoke,patch.object(d.n,'publish') as publish:
    plan=d.instance_feeds('prev',3,feeds)
    assert not plan['saved'] and plan['added']==2
    reject(lambda:d.instance_feeds('prev',3,feeds[::-1],plan['plan_id']))
    reject(lambda:d.instance_feeds('prev',3,feeds+feeds))
    reject(lambda:d.instance_feeds('prev',3,feeds+[d.InstanceFeed(source=6,target=9)]))
    publish.assert_not_called()
    assert d.instance_feeds('prev',3,feeds,plan['plan_id'])['revision']=='new'
    publish.assert_called_once()
    previous=answer(None,None,dict(assets=dict(feeds=raw,template=3,verify_links=True)))
    invoke.side_effect=[previous]
    assert not d.instance_feeds('prev',3,feeds,plan['plan_id'])['saved']
    for field,value in dict(field=9,instance=99,source=44,target=77,type='OTHER',added=True).items():
        bad=[dict(previous['rows'][0],**{field:value}),previous['rows'][1]]
        invoke.side_effect=[dict(rows=rows,changed=True),dict(rows=bad,changed=False)]
        reject(lambda:d.instance_feeds('prev',3,feeds,plan['plan_id']))
    publish.assert_called_once()
summary=d.summarize([dict(id=i,kind='archive',field='enabled') for i in range(256)])
header=dict(revision='a'*32,parent='b'*32,design_summary=summary)
assert d.journal_entry(header)['objects']==256
summary['objects']=257
reject(lambda:d.journal_entry(header))
summary.update(objects=256,fields={'screen':{'fill':256}})
reject(lambda:d.journal_entry(header))
async def run():
    async with connect(profile='objects') as (_,call):
        await call('native_instance_link_plan',expected_revision='demo',template_id=3,feeds=raw+raw,error='duplicate')
        await call('native_instance_link_apply',expected_revision='demo',template_id=3,feeds=raw+[dict(source=6,target=8)],
                   plan_id='test',error='source also used')
asyncio.run(run())
print('PASS typed link planning, reopen drift, single publication, broad archive journal and stdio')
