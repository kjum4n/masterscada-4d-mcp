"""BOOL network tables and strict unsupported-shape checks."""
import sys,asyncio,copy
from client import connect,entry
sys.path.insert(0,str(entry.parent))
import native_vectors as v
def reject(model):
    try:v.vectors(model)
    except v.n.ToolError:return
    raise AssertionError('unsupported graph accepted')
def pin(i,typ='Input'):return dict(id=i,access=typ,type='BOOL',name='P'+str(i))
def contact(i,mode='None',kind='Contact'):return dict(kind=v.P+kind,reference=i,value=mode)
def line(*children):return dict(kind=v.P+'PowerLine',children=list(children))
def arm(*children):return dict(kind=v.P+'PowerBranch',children=list(children))
def ladder(parts,count):
    return dict(language='LAD',nodes=[line(*parts,contact(10,kind='Coil'))],edges=[],
                pins=[pin(i+1) for i in range(count)]+[pin(10,'Output')])
ld=ladder([arm(line(contact(1)),line(contact(10))),contact(2,'Inverse')],2)
table,req,judge,finish=v.vectors(ld)
assert table['feedback'] and len(table['vectors'])==8 and table['checks']==16
for x in table['vectors']:
    assert x['expected']==((x['inputs']['InputA'] or x['previous']) and not x['inputs']['InputB'])
assert not judge([])['passed']
reject(ladder([contact(1),contact(10,'Inverse')],1))
reject(ladder([contact(1),contact(10)],1))
reject(ladder([contact(1,'Rising')],1))
reject(ladder([contact(13)],1))
many=v.vectors(ladder([contact(i+1) for i in range(5)],5))
assert many[0]['checks']==32 and many[3]<400
def port(i,name):
    return dict(port=dict(id=i,name=name),free=name=='En',value='True' if name=='En' else None)
def edge(a,b):return dict(source=dict(id=a),target=dict(id=b),modifier=None)
fbd=dict(language='FBD',pins=[pin(1),pin(2),pin(3,'Output')],edges=[edge(1,6),edge(2,7),edge(8,3)],
         nodes=[dict(kind=v.P+'POUTypeUsage',type='XOR',ports=[port(i,n) for i,n in enumerate(['En','EnO','IN1','IN2','Q'],4)])])
assert [x['expected'] for x in v.vectors(fbd)[0]['vectors']]==[False,True,True,False]
for key,value in [('edges',[edge(1,6),edge(1,7),edge(8,3)]),('nodes',[dict(fbd['nodes'][0],type='TON')])]:
    reject(dict(fbd,**{key:value}))
bad=copy.deepcopy(fbd)
bad['edges'][0]['modifier']='Inverse'
reject(bad)
from native_inspect import VectorPair
import logic_trace as trace
from xml.etree.ElementTree import fromstring
for graph in (ld,fbd):
    for row in v.vectors(graph)[0]['vectors']:
        out=trace.explain(graph,row['inputs'],row['previous'],True)
        assert out['result']==row['expected'] and out['check_scan']==row['check_scan']
        assert fromstring(out['svg']).tag.endswith('svg')
        assert out['steps'][-1]['result']==out['result']
        if graph is ld:
            assert out['steps'][1]['value']==row['previous']
            assert out['steps'][2]['kind']=='merge' and out['steps'][3]['closed']==(not row['inputs']['InputB'])
        else:assert out['steps'][0]['operation']=='XOR'
for graph,values,previous in [(ld,{'InputA':True,'InputB':False},None),(ld,{},True),
                              (fbd,{'InputA':True,'InputB':False},False),(fbd,{'InputA':True,'InputB':0},None)]:
    try:trace.explain(graph,values,previous)
    except v.n.ToolError:pass
    else:raise AssertionError('ambiguous inputs')
bad=copy.deepcopy(ld)
bad['pins'][0]['name']='<script>&'
svg=trace.explain(bad,dict(InputA=True,InputB=False),False,True)['svg']
assert '<script>' not in svg and '&lt;script&gt;' in svg
print('PASS path state, self-hold, branch merge, gate inputs, optional escaping and exact scan mapping')
assert table['influence']['InputB']['forced_output']=={'true':False}
assert table['influence']['InputB']['lowered']==3
left=v.vectors(fbd)[0]
right=copy.deepcopy(left)
right['input_pins'].reverse()
assert v.compare(left,right)['equal_in_table']
right['input_pins'][0]['name']='Different'
def bad_map(pairs):
    try:v.compare(left,right,pairs)
    except v.n.ToolError:return
    raise AssertionError('mapping accepted')
bad_map(None)
bad_map([VectorPair(left=1,right=2),VectorPair(left=2,right=2)])
assert v.compare(left,right,[VectorPair(left=1,right=2),VectorPair(left=2,right=1)])['equal_in_table']
cross=v.compare(table,left)
assert cross['cases']==8 and not cross['equal_in_table']
silent=v.vectors(ladder([contact(1),contact(1,'Inverse'),contact(2)],2))[0]
assert silent['influence']['InputB']['insensitive']
async def run():
    async with connect() as (_,call):
        await call('native_logic_compare',expected_revision='fixture',left_program=1,right_program=1,error='two programs')
        await call('native_logic_test',expected_revision='fixture',program_id=1,exhaustive=True,error='Runtime disabled')
        await call('native_logic_vectors',expected_revision='fixture',program_id=1,error='Prepare the isolated')
asyncio.run(run())
print('PASS boolean vectors, self-hold, prior states, feedback veto, gate checks and disabled Runtime')
