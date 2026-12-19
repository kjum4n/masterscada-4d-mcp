"""Check correspondence and safe fan-out for inherited archive settings."""
from copy import deepcopy
import sys,asyncio
from client import connect,entry
sys.path.insert(0,str(entry.parent))
import native_design as d

def reject(fn):
    try:fn()
    except d.p.ToolError:return
    raise AssertionError('invalid template update accepted')

info=dict(template=dict(id=1,parameters=[dict(id=11,name='Flow',type='REAL')]),
          instances=[dict(id=i,local=True,parameters=[dict(id=i+10,name='Flow',type='REAL')]) for i in [2,3]])
before=[dict(id=i+10,parent=i,name='Flow',type='REAL',enabled=False,template=0,links=[]) for i in [1,2,3]]
request=[dict(id=11,enabled=True,template=8,expected_enabled=False,expected_template=0)]
expanded=d.template_archive_rows(request,before,info)
assert [r['id'] for r in expanded]==[11,12,13] and len(request)==1
after=[dict(r,enabled=True,template=8,local_template=True) for r in before]
change=dict(before=before,after=after,changed=True)
assert len(d.verify_archives(expanded,change))==6
for key,value in dict(id=11,name='Wrong',type='BOOL',parent=8,enabled=True,template=22).items():
    bad=deepcopy(before)
    bad[-1][key]=value
    reject(lambda:d.template_archive_rows(request,bad,info))
for key,value in dict(enabled=False,template=9,links=['new'],local_template=False).items():
    bad=deepcopy(change)
    bad['after'][1][key]=value
    reject(lambda:d.verify_archives(expanded,bad))
for wrong in [before[:-1],before[::-1]]:
    reject(lambda:d.template_archive_rows(request,wrong,info))
info['instances'][0]['local']=False
reject(lambda:d.template_archive_rows(request,before,info))
reject(lambda:d.template_archive_rows([dict(id=12)],before,info))
async def run():
    async with connect(profile='objects') as (_,call):
        args=dict(template_id=1,expected_revision='test')
        for ids in ([],[2,2],list(range(1,18))):
            await call('native_template_archives',**args,ids=ids,error='invalid IDs')
        await call('native_template_archive_plan',**args,targets=[dict(request[0],enabled=False)],error='disable preserves template')
asyncio.run(run())
print('PASS template archive selection, inheritance, drift, link guards, stdio')
