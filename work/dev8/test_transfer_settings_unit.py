from pathlib import Path
from copy import deepcopy
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import logic_assets as a
def device(i,v,b):
    def f(name,t,value,k):
        return dict(name=name,id=i*10+k,type=t,value=str(value),shape=None,sources=[],consumers=[100])
    return dict(id=i,local=True,parameters=[f('Level','INT',v,1),f('Status','BOOL',b,2)])
src=dict(template=device(1,10,False),instances=[device(2,17,True),device(3,10,False),device(4,12,False)],
         revision='a'*32,truncated=False,types=[],reserved=[])
baseline=deepcopy(src)
def test(targets,source=None,replace=False,data=src):
    return a.transfer_settings(data,[11,12],targets,source,replace)
blocked=test([3,4],2)
assert not blocked['valid'] and blocked['protected']==1 and not blocked['batch']
copy=test([3,4],2,True)
assert copy['valid'] and len(copy['batch']['changes'])==4 and copy['rows'][0]['consumer_count']==1
assert [x['value'] for x in copy['batch']['changes']]==[17,17,True,True]
assert test([3])['batch'] is None and test([4])['protected']==1
assert test([4],None,True)['batch']['changes'][0]['value']==10
for bad in [lambda:test([2],2),lambda:test([3,3]),lambda:test([7]),lambda:test([3],data=dict(src,truncated=True)),
            lambda:a.transfer_settings(src,[11,11],[3]),lambda:a.transfer_settings(src,[31],[3])]:
    try:bad()
    except a.n.ToolError:pass
    else:raise AssertionError('invalid transfer')
for position in (0,1):
    altered=deepcopy(src)
    altered['instances'][position]['parameters'][0]['sources']=[999]
    try:test([3],2,True,altered)
    except a.n.ToolError:pass
    else:raise AssertionError('linked input')
assert baseline==src
print('PASS direct instance settings, linked inputs, protected values, explicit override, no-op, no partial batch')