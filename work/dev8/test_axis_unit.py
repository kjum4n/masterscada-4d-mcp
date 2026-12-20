"""Only expand eligible axes. Never shrink, change routing or bypass the pen planner."""
import sys,copy
from client import entry
sys.path.insert(0,str(entry.parent))
import pen_preview as pen

def fixture(lo,hi):
    row=dict(kind='pen',id=1,path=[1,2,3,4],scope='project',editable=['min_y','max_y'],locked=[],
             values=dict(constant=True,source_id=30,visible=True,autoscale=False,min_y=0,max_y=100))
    fact=dict(pen=1,axis='outside',outside=['below','above'],minimum=dict(value=lo),maximum=dict(value=hi),passed=True,unique_good=3)
    return (dict(revision='a'*32,trend=4,items=[row]),dict(findings=[],history=dict(
        pens=[fact],audit=dict(max_gap_ms=1500),archive_sha256='f'*64)))
def fit(data,review,padding=5,step=10.0):
    return pen.fit_manual(data,review,[1],padding,step)
def reject(*args):
    try:fit(*args)
    except pen.d.p.ToolError:return
    raise AssertionError('unsafe expansion accepted')
base=fixture(-4,115)
tested=fit(*base)
assert not tested['saved'] and tested['valid']
assert tested['batch']['items'][0]['fields']==dict(min_y=-10.0,max_y=130.0)
assert not tested['batch']['allow_rebind']
assert fit(*fixture(-0.11,50),0,0.1)['batch']['items'][0]['fields']==dict(min_y=-0.2)
assert fit(*fixture(30,101),10,5)['batch']['items'][0]['fields']==dict(max_y=115.0)
for args in [(55,1),(10,0),(0,float('nan'))]:reject(*base,*args)
reject(*fixture(-1e11,0))
for key,value in [('visible',False),('autoscale',True),('group','same')]:
    a,b=copy.deepcopy(base)
    a['items'][0]['values'][key]=value
    reject(a,b)
a,b=copy.deepcopy(base)
a['items'][0]['locked']=['min_y']
assert fit(a,b)['batch'] is None
a['items'][0]['scope']='library'
reject(a,b)
for patch in [dict(unique_good=1),dict(passed=False),dict(axis='unknown')]:
    a,b=copy.deepcopy(base)
    b['history']['pens'][0].update(patch)
    reject(a,b)
a,b=fixture(30,60)
b['history']['pens'][0].update(axis='inside_observed',outside=[])
assert fit(a,b)['unchanged']==[1] and not fit(a,b)['changes']
b['history']['audit']={}
reject(a,b)
print('PASS axis bounds, decimal rounding, output-only changes, scope, stale quality, no shrink and shared axes')
