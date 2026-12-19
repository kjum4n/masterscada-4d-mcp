from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import native_inspect as i
a=dict(widget=1,direction='display',property='visible',signal=11,owner=101,signal_path=[dict(type='Attribute',name='A')])
b=dict(a,widget=2,signal=12,owner=102)
pair=i.WidgetPair(template=1,candidate=2)
def check(left,right):
    return i.compare_routes(left,right,101,102,[pair])
assert check([a],[b])['passed']
for left,right,code in [
    ([],[],'no_routes'),([a],[],'missing_route'),([],[b],'extra_route'),
    ([a],[b,b],'ambiguous'),([dict(a,owner=102)],[b],'wrong_template_owner'),
    ([a],[dict(b,owner=101)],'wrong_candidate_owner'),([a],[dict(b,signal_path=[])],'unknown_path'),
    ([a],[dict(b,signal_path=[dict(type='Attribute',name='B')])],'wrong_path'),
    ([a],[dict(b,signal_path=[dict(type='Field',name='A')])],'wrong_path')]:
    result=check(left,right)
    assert not result['passed'] and result['issues'][0]['code']==code,result
assert not check([a],[dict(b,direction='command')])['passed']
try:i.compare_routes([a],[b],101,102,[pair,pair])
except i.p.ToolError:pass
else:raise AssertionError('duplicate widget pair')
print('PASS relative names and types, wrong equipment, command direction, missing/ambiguous connections')
