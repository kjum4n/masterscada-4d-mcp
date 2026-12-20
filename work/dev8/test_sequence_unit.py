"""Only declared standard gates and validated timings enter synthetic playback."""
import sys,asyncio,copy
from client import connect,entry
sys.path.insert(0,str(entry.parent))
import native_vectors as v
def port(i,name,val=None,field=None):
    return dict(port=dict(id=i,name=name),free=name in ('En','PT'),value=val,field=field)
def edge(a,b):return dict(source=dict(id=a),target=dict(id=b),modifier=None)
pins=[dict(id=1,name='Кнопка',access='Input',type='BOOL'),dict(id=2,name='Задержка',access='Output',type='BOOL')]
timer=dict(kind=v.P+'POUTypeUsage',type='TON',ports=[port(3,'En','True'),port(4,'EnO'),port(5,'IN'),
           port(6,'Q'),port(7,'ET'),port(8,'PT','T#500ms','pt')])
graph=dict(language='FBD',pins=pins,nodes=[timer],edges=[edge(1,5),edge(6,2)])
frames=[dict(scan=30,inputs={'Кнопка':True}),dict(scan=42,expect={'Задержка':True})]
def run(d,steps=frames):
    return v.sequence(d,[v.n.st.Frame(**r) for r in steps])
def reject(d,steps=frames):
    try:run(d,steps)
    except (v.n.ToolError,ValueError):return
    raise AssertionError('unsafe sequence')
plan,req,judge,finish=run(graph)
assert plan['blocks'][0]['pt_ms']==500 and finish==47 and plan['checks']==1
assert 'Кнопка' not in str(req) and 'Задержка' not in str(req)
checked=judge([dict(ScanNo=42,InPin1=True,OutPin1=True)])
assert checked['passed'] and checked['checks'][0]['signal']=='Задержка'
assert not judge([])['passed']
reject(graph,[frames[1],frames[0]])
reject(graph,[dict(scan=32,expect={'Unknown':True})])
reject(graph,[dict(scan=32,expect={'Задержка':1})])
reject(dict(graph,edges=[edge(1,5),edge(7,2)]))
reject(dict(graph,edges=[edge(1,5),dict(edge(6,2),modifier='Inverse')]))
for name,value in [('free',False),('value','T#-1ms'),('field',None)]:
    bad=copy.deepcopy(graph)
    bad['nodes'][0]['ports'][-1][name]=value
    reject(bad)
async def test():
    async with connect() as (_,call):
        args=dict(expected_revision='test',program_id=1,frames=frames)
        await call('native_sequence_test',**args,plan_id='bad',error='Runtime disabled')
        await call('native_sequence_plan',**args,error='Prepare the isolated')
asyncio.run(test())
print('PASS named scenarios, safe synthetic pin aliases, literals, missing scans, modifiers and opt-in')
