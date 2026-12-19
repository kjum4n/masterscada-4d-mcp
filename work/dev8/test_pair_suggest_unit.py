import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import native_inspect as n
def pin(widget,owner=1,name='A',direction='display',field='Value'):
    return dict(widget=widget,owner=owner,signal_path=[dict(type='Attribute',name=name)],
                direction=direction,property=field)
a=pin(10)
b=pin(20,2)
def run(left,right):
    return n.suggest_pairs(left,right,1,2)
ok=run([a,pin(10,1,'Start','command','Pressed')],[pin(20,2,'Start','command','Pressed'),b])
assert ok['complete'] and ok['pairs']==[dict(template=10,candidate=20)]
for left,right,code in [
    ([a,pin(11)],[b],'duplicate_signature'),([a],[b,pin(21,2)],'duplicate_signature'),
    ([a,a],[b],'repeated_pin'),([a,pin(10,3)],[b],'mixed_ownership'),
    ([a],[dict(b,signal_path=[])],'incomplete_path'),([a],[dict(b,direction='command')],'unmatched'),
    ([a],[dict(b,property='Text')],'unmatched'),([a],[pin(20,2,'a')],'unmatched'),
    ([],[],'no_pairs')]:
    result=run(left,right)
    assert not result['complete'] and result['pairs']==[] and code in [x['code'] for x in result['issues']]
broken=run([a,dict(direction='ambiguous')],[b])
assert not broken['complete'] and broken['matched']==1
large=run([pin(i+1,1,str(i)) for i in range(33)],[pin(i+100,2,str(i)) for i in range(33)])
assert large['truncated'] and len(large['pairs'])==32 and not large['complete']
print('PASS widget signature pairing, reversed pin order, ambiguity, missing properties, direction and result caps')
