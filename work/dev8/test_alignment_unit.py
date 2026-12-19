from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import runtime_online as a
def point(t,value=1,code=0):
    return a.point(dict(value=value,sourceTime=t,statusCode=code),'INT',20,500)
live=[point(None),point(1),point(1),point(2),point(3),point(4,None),point(5),point(6),point(7),point(8,0,None),point(9)]
archive=[point(1),point(2),point(2),point(4),point(5,2,5),point(6),point(7,0),point(8,0),point(9,0,None)]
result=a.align_samples(live,archive)
assert result['counts']==dict(no_timestamp=1,ambiguous=3,no_exact_record=1,null_value=1,nonzero_quality=1,
                              equal=1,different=1,equal_quality_unknown=1,different_quality_unknown=1)
assert result['exact_pairs']==6 and result['examples'][0]['state']=='different'
assert sum(result['counts'].values())==len(live)
data=[point(t) for t in range(1,13)]
test=a.align_samples(data,data[:-1]+[point(12,2)])
assert test['examples_truncated'] and test['examples'][0]['state']=='different'
assert not a.align_samples([point(2)],[point(3)])['exact_pairs']
for names,seconds in [([],1),(['A'],6),(['A']*5,1)]:
    try:a.archive_compare(names,seconds)
    except a.ToolError:pass
    else:raise AssertionError('invalid comparison bounds')
print('PASS separate time, duplicates, priority of mismatches, nulls, nonzero and unknown quality')
