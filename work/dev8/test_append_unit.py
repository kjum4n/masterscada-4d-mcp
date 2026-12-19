"""Check bounded appends, owner pins, conflicts, presets and preservation of prior instances."""
import sys,asyncio
from pathlib import Path
from copy import deepcopy
from client import connect
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import logic_assets as a

def row(i,name,setting='10'):
    return dict(id=i,parent=12,name=name,owner='Station',local=True,parameters=[
        dict(id=i*10,name='TargetRate',value=setting,type='INT',sources=[],consumers=[],shape=None)])
data=dict(catalog=[dict(id=1,name='Unit',uses=1,fields=1)],reserved=[],types=[],
          template=row(1,'Unit'),instances=[row(2,'PumpA')],truncated=False)
args=dict(existing_owner_id=12,owner='Station',equipment=[dict(name='PumpB',values={'TargetRate':31})])
def req(info,**kw):
    batch=a.Batch(**dict(args,**kw))
    return a.prepare(info,batch)[0]
def reject(fn):
    try:fn()
    except (ValueError,a.n.ToolError):return
    raise AssertionError('invalid append')
raw=req(data)
assert raw['existing_owner_id']==12 and not a.appended(data,raw)
reply=dict(template=1,types=[],created=[3])
after=deepcopy(data)
after['instances'].append(row(3,'PumpB','31'))
after['catalog'][0]['uses']=2
assert a.verify(data,raw,reply,after)['preserved_instances']==1
assert a.appended(after,raw)==after['instances'][1:]
reject(lambda:req(data,existing_owner_id=True))
reject(lambda:req(data,existing_owner_id=0))
reject(lambda:req(data,extensions=[dict(id=1,length=4)]))
reject(lambda:req(data,changes=[dict(instance=2,parameter=20,expected='10',value=20)]))
reject(lambda:a.appended(after,req(after,owner='Other')))
reject(lambda:a.appended(after,req(after,equipment=[dict(name='PumpB'),dict(name='PumpC')])))
reject(lambda:a.appended(after,req(after,equipment=[dict(name='PUMPB')])))
reject(lambda:a.appended(after,req(after,equipment=[dict(name='PumpB',values={'TargetRate':17})])))
wrong=deepcopy(after)
wrong['instances'][1]['parent']=99
reject(lambda:a.verify(data,raw,reply,wrong))
wrong=deepcopy(after)
wrong['instances'][0]['parameters'][0]['consumers']=[91]
reject(lambda:a.verify(data,raw,reply,wrong))
wrong=deepcopy(after)
wrong['instances'][1]['parameters'][0]['sources']=[23]
reject(lambda:a.appended(wrong,raw))
wrong=deepcopy(after)
wrong['instances'][1]['local']=False
reject(lambda:a.appended(wrong,raw))
async def main():
    async with connect(profile='objects') as (session,call):
        tools={t.name:t for t in (await session.list_tools()).tools}
        for name in ('native_object_plan','native_object_apply'):
            assert 'existing_owner_id' in str(tools[name].input_schema)
if __name__=='__main__':
    asyncio.run(main())
    print('PASS existing owner, presets, no-op, mixed names, ownership, drift and stdio schemas')
