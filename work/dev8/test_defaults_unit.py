from copy import deepcopy
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import logic_assets as a
def row(i,value):
    return dict(id=i,local=True,parameters=[dict(id=10*i,name='Target',value=str(value),type='INT',shape=None,sources=[],consumers=[100])])
before=dict(template=row(1,10),instances=[row(2,10),row(3,17),row(4,10)],truncated=False)
after=dict(template=row(1,24),instances=[row(2,24),row(3,17),row(4,10)],truncated=False)
choice=a.DefaultEdit(parameter=10,expected='10',value=24)
edits=a.default_edits(before,[choice])
result=a.default_effects(before,after,edits)
assert [x['status'] for x in result]==['propagated','different_value_preserved','unchanged']
assert a.default_edits(after,[choice.model_copy(update={'expected':'24'})])==[]
def reject(f):
    try:f()
    except (a.n.ToolError,ValueError):pass
    else:raise AssertionError('accepted unsafe default edit')
reject(lambda:a.default_edits(before,[choice,choice]))
reject(lambda:a.default_edits(after,[choice]))
reject(lambda:a.default_edits(dict(before,truncated=True),[choice]))
for key,value in [('sources',[2]),('shape',8),('value',None),('type','BOOL')]:
    bad=deepcopy(before)
    bad['instances'][0]['parameters'][0][key]=value
    reject(lambda:a.default_edits(bad,[choice]))
for key,value in [('consumers',[]),('shape',9),('value','24'),('id',5)]:
    bad=deepcopy(after)
    bad['instances'][1]['parameters'][0][key]=value
    reject(lambda:a.default_effects(before,bad,edits))
reject(lambda:a.default_effects(before,dict(after,instances=[]),edits))
assert before['template']['parameters'][0]['value']=='10'
print('PASS default propagation, preserved overrides, equal values, stale instance data and link invariants')