"""Review actual selected input pins independently of link creation."""
import asyncio,sys
from copy import deepcopy
from client import connect,entry
sys.path.insert(0,str(entry.parent))
import logic_assets as a

def expect(i,s):
    return a.ExpectedLink(instance=i,parameter=10,source=s)

def sample(i,*sources):
    return dict(id=i,name='Device'+str(i),local=True,
                parameters=[dict(id=100+i,name='Flow',type='REAL',sources=list(sources))])

data=dict(revision='fixture',truncated=False,template=dict(id=5,parameters=[dict(id=10,name='Flow',type='REAL')]),
          instances=[sample(1,40),sample(2,41),sample(3,42,43),sample(4),sample(5,41)])
before=deepcopy(data)
def check(*expected):return a.link_review(data,expected)
assert check(expect(1,40),expect(4,None))['passed']
assert check(expect(1,41),expect(2,40))['crossed_pairs']==[[101,102]]
report=check(expect(1,41),expect(2,40),expect(5,41))
assert not report['crossed_pairs'] and report['shared_sources']==[dict(source=41,targets=[102,105],expected=False)]
assert check(expect(2,41),expect(5,41))['shared_sources'][0]['expected']
assert check(expect(1,None),expect(3,42),expect(4,40))['counts']==dict(unexpected=1,ambiguous=1,missing=1)
assert data==before

def reject(d,*items):
    try:a.link_review(d,items)
    except a.n.ToolError:return
    raise AssertionError('unexpected acceptance')

one=expect(1,40)
reject(data,one,one)
reject(data,expect(1,101))
reject(data,expect(9,40))
reject(dict(data,truncated=True),one)
reject(dict(data,instances=[sample(1),sample(1)]),one)
reject(dict(data,instances=[dict(sample(1),local=False)]),one)
reject(dict(data,instances=[sample(1,True)]),one)
for mutation in [dict(type='INT'),dict(shape=[1]),dict(name='Unknown')]:
    copy=deepcopy(data)
    copy['instances'][0]['parameters'][0].update(mutation)
    reject(copy,one)
reject(data,*[expect(i,42) for i in range(1,34)])

async def run():
    async with connect(profile='review') as (_,call):
        args=dict(expected_revision='demo',template_id=5)
        await call('native_instance_link_review',**args,expected=[one.model_dump()]*2,error='distinct')
        await call('native_instance_link_review',**args,expected=[dict(instance=1,parameter=10)],error='source')
        await call('native_instance_link_review',**args,expected=[dict(one.model_dump(),source=True)],error='source')
asyncio.run(run())
print('PASS selected links, missing, unexpected, type, ambiguity, shared and crossed feeds, stdio')
