"""Direct stored routes. No project files or equipment."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import native_inspect as ni
rules=[ni.ExpectedWire(widget=k,direction=kind,signal=k+10,property=prop)
       for k,kind,prop in [(1,'command','IsChecked'),(2,'command','IsChecked'),(3,'display','Fill')]]
rows=[dict(r.model_dump(),terminal=r.widget*2,id=i) for i,r in enumerate(rules,1)]
assert ni.check_wires(rows,rules)['passed']
assert not ni.check_wires(rows,[])['passed']
rows[1]['signal']=11
assert ni.check_wires(rows,rules)['issues']==[dict(code='wrong_signal',expectation=1)]
rows[1]['signal']=12
rows.append(dict(rows[2],signal=44,id=4))
issues=ni.check_wires(rows,rules)['issues']
assert [x['code'] for x in issues]==['multiple_providers','ambiguous']
rows[3]['terminal']=20
rules[2].terminal=6
assert ni.check_wires(rows,rules)['passed']
assert ni.check_wires(rows[1:],rules)['issues'][0]['code']=='missing'
print('PASS display and command routing, crossed signals, missing edges, shared properties and duplicate drivers')
