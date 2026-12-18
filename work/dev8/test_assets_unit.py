"""Synthetic instances, aggregate IO projection, dependency paths and fail-closed checks."""
from copy import deepcopy
from pathlib import Path
import sys,asyncio
from client import connect
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import logic_assets as a

def reject(fn):
    try:fn()
    except (a.n.ToolError,ValueError):return
    raise AssertionError('expected rejection')

s=dict(id=10,name='TestFrame',kind='STRUCT',fields=[dict(id=11,name='Amount',type='INT')],element=None,axes=None)
t=dict(id=20,name='TestGrid',kind='ARRAY',fields=None,element='INT',
       axes=[dict(id=21,start=1,length=2),dict(id=22,start=5,length=3)])
def row(k,v):
    p=dict(id=k*10,name='Level',type='INT',value=str(v),shape=None,sources=[],consumers=[999])
    return dict(id=k,name='Device'+str(k),parameters=[p],local=True,owner='Line')
data=dict(template=row(5,10),types=[s,t],instances=[row(6,10),row(7,17),row(8,25)],truncated=False,
          catalog=[dict(id=5,name='Device5',uses=3,fields=1)],reserved=['TestFrame','TestGrid'])
patch=dict(instance=6,parameter=60,expected='10',value=22)
second=dict(instance=7,parameter=70,expected='17',value=38)
def prepare(items,source=data):return a.prepare(source,a.Batch(changes=items))
raw,impact=prepare([patch,second])
assert len(impact)==2 and impact[0]['direct_consumers']==[999]
assert raw['changes'][0]['value']=='22' and data['instances'][0]['parameters'][0]['value']=='10'
out=deepcopy(data)
for item,v in zip(out['instances'],['22','38']):item['parameters'][0]['value']=v
reply=dict(template=5,created=[],types=[])
assert a.verify(data,raw,reply,out)['verified_changes']==2
for k in (0,1,2):
    wrong=deepcopy(out);wrong['instances'][k]['parameters'][0]['consumers']=[]
    reject(lambda:a.verify(data,raw,reply,wrong))
wrong=deepcopy(out);wrong['template']['parameters'][0]['value']='22'
reject(lambda:a.verify(data,raw,reply,wrong))
for kw in [dict(instance=9),dict(parameter=70),dict(expected='9'),dict(value=10),dict(value=True),dict(value=32768)]:
    reject(lambda:prepare([dict(patch,**kw)]))
reject(lambda:prepare([patch,patch]))
reject(lambda:prepare([patch],dict(data,truncated=True)))
linked=deepcopy(data);linked['instances'][0]['parameters'][0]['sources']=[87]
reject(lambda:prepare([patch],linked))
def axis(length):return dict(start=0,length=length)
def shape(axes):return a.validate_shape(a.Shape(name='TestBuffer',kind='ARRAY',axes=axes,element='BOOL'))
shape([axis(4),axis(4),axis(4)])
for axes in [[axis(0)],[axis(65)],[axis(5),axis(5),axis(5)],[axis(1)]*4]:reject(lambda:shape(axes))
reject(lambda:a.validate_shape(a.Shape(name='FrameData',kind='STRUCT',fields=[dict(name='N',type='INT'),dict(name='n',type='REAL')])))
reject(lambda:a.prepare(data,a.Batch(shapes=[a.Shape(name='TestFrame',kind='ARRAY',element='INT',axes=[axis(4)])])))
p=a.Replay(struct_id=10,array_id=20,field='Amount',parameter='Level',instance_ids=[6,7,8])
req,judge=a.recipe(out,p)
body=req['steps'][-1]['unit']['body']
assert 'BufferData[1,5]' in body and 'BufferData[2,7]' in body and 'BufferData[1,6]' in body
assert 'TestFrame' not in str(req) and 'TestGrid' not in str(req)
rows=[dict(ScanNo=k,**{prefix+str(i):v for i,v in enumerate([22,38,25]) for prefix in ('ArrayOut','RecordOut')}) for k in [30,40,50]]
assert judge(rows)['passed_count']==18 and not judge(rows[1:])['passed']
rows[0]['ArrayOut0']=9
assert judge(rows)['passed_count']==17 and not judge(rows)['passed']
reject(lambda:a.recipe(linked,p))
for kw in [dict(instance_ids=[6,6]),dict(instance_ids=[6,11]),dict(field='Missing'),dict(struct_id=20)]:
    reject(lambda:a.recipe(data,p.model_copy(update=kw)))
d=a.dependencies(dict(edges=[dict(source=i,target=j) for i,j in [(1,2),(2,3),(3,2),(4,1)]]),[2],3)
assert {x['id'] for x in d['affected']}=={1,3,4}
assert d['requires']==[dict(id=3,path=[2,3])]
assert next(x['path'] for x in d['affected'] if x['id']==4)==[2,1,4]
async def main():
    async with connect() as (session,c):
        await c('native_dependencies',expected_revision='x',seeds=[5,5],error='seed IDs')
        await c('native_aggregate_test',expected_revision='x',template_id=5,probe=p.model_dump(),error='Runtime disabled')
asyncio.run(main())
print('PASS: aggregate definitions, batch safeguards, template and link stability, path and probe checks')
