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
window=dict(signal='Задержка',start=30,earliest=34,latest=36,end=44,to=True)
def timed(*windows):
    return v.sequence(graph,[v.n.st.Frame(**f) for f in frames],[v.n.st.TransitionWindow(**w) for w in windows])
summary,_,judge,stop=timed(window)
assert stop==49 and summary['windows']==[window]
def trace(at):
    return [dict(ScanNo=i,InPin1=True,OutPin1=i>=at) for i in range(30,45)]
for at,status in [(30,'wrong_initial'),(33,'early'),(34,'passed'),(36,'passed'),(37,'late'),(45,'no_transition')]:
    out=judge(trace(at))
    assert out['windows'][0]['status']==status and out['passed']==(status=='passed')
rows=trace(35)
for bad,reason in [(rows[1:],'missing'),(rows+[rows[0]],'duplicate'),
                   ([dict(rows[0],InPin1=False)]+rows[1:],'input_mismatch'),
                   ([dict(rows[0],OutPin1=0)]+rows[1:],'invalid_value')]:
    report=judge(bad)
    assert not report['passed'] and report['passed_count']==1 and report['windows'][0]['invalid'][0]['reason']==reason
assert judge(rows[::-1])['windows'][0]['status']=='out_of_order'
rows[9]['OutPin1']=False
assert judge(rows)['windows'][0]['status']=='unstable'
for changes in [dict(signal='Кнопка'),dict(earliest=30),dict(latest=46),dict(end=401),dict(to=1),dict(to=False)]:
    try:timed(dict(window,**changes))
    except (v.n.ToolError,ValueError):continue
    raise AssertionError('invalid window accepted')
try:timed(window,window)
except v.n.ToolError:pass
else:raise AssertionError('overlap accepted')
async def test():
    async with connect() as (_,call):
        args=dict(expected_revision='test',program_id=1,frames=frames)
        await call('native_sequence_test',**args,plan_id='bad',error='Runtime disabled')
        await call('native_sequence_plan',**args,error='Prepare the isolated')
asyncio.run(test())
print('PASS named scenarios, safe synthetic pin aliases, literals, missing scans, modifiers and opt-in')
