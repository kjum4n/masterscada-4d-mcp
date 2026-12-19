from pathlib import Path
from unittest.mock import patch
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import runtime_online as a
from pydantic import ValidationError
def rule(op,value):return a.NumericCondition(op=op,value=value)
def sample(t,v,q='good'):return dict(source_ms=t,value=v,quality=q)
conditions=[rule('GreaterThan',5),rule('LessThan',15)]
rows=[sample(i,i/2) for i in range(1,41)]
selected=a.select_numeric(rows,conditions)
assert selected['matched_sum']==190 and selected['matched']==19 and selected['matched_mean']==10
assert selected['failed_per_condition']==[10,11] and selected['rejected']==21
assert a.select_numeric([],conditions)['matched_sum'] is None
bad=[sample(1,10),sample(1,12),sample(2,None),sample(3,5,'unknown'),sample(4,6,'nonzero')]
assert a.select_numeric(bad,conditions)['excluded']==5
assert a.select_numeric(rows,[rule('EqualTo',5),rule('NotEqualTo',5)])['matched']==0
assert a.select_numeric(rows,[rule('GreaterThanOrEqualTo',10),rule('LessThanOrEqualTo',10)])['matched']==1
for op,v in [('Other',2),('LessThan',True),('EqualTo','3'),('NotEqualTo',1e18)]:
    try:rule(op,v)
    except ValidationError:pass
    else:raise AssertionError('invalid predicate')
with patch.object(a,'profile',return_value=dict(tags={'A':[1,'BOOL'],'B':[2,'REAL']})),patch.object(a,'observe',side_effect=AssertionError):
    for args in [(3,conditions,10),(1,conditions,10),(2,[],1),(2,conditions*5,10),(2,conditions,301)]:
        try:a.filter_preview(*args)
        except a.ToolError:pass
        else:raise AssertionError('unexpected archive access')
print('PASS live report filter math, excluded samples, empty sum, typed predicates and preflight')
