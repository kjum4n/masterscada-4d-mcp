"""Generator contracts and rejection of incomplete observations. No MasterSCADA needed."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
from demo_simulation import recipe
from demo_bench import evaluate
for n in (1,2,3):
 for travel in (10,20,25,50):
  for delay in range(1,9):
    opts=dict(pumps=n,travel=travel,feedback=delay)
    spec,phases=recipe(**opts)
    auto,checks=recipe(**opts,exercise=True)
    assert phases==checks and len(phases)==31
    a,b=spec['steps'],auto['steps']
    assert a[2]['algorithm'].split('OldMode :=')[1]==b[2]['algorithm'].split('OldMode :=')[1]
    assert a[2]['algorithm']!=b[2]['algorithm'] and a[4:]==b[4:]
    assert a[2]['algorithm'].count('OR EdgeReset THEN')==0
    assert 'EdgeReset AND VAlarm AND NOT VFault' in a[2]['algorithm']
    assert all(0<=g['x']<=1280-g['width'] and 0<=g['y']<=768-g['height'] for g in a[3]['elements'])
    assert len(a[3]['elements'])==len({g['name'] for g in a[3]['elements']})
    keys=[x['target'][-1] for x in a[5]['commands']]+[x['source'][-1] for x in a[4]['bindings']]
    assert sorted(keys)==sorted(p['name'] for p in a[1]['parameters'])
    assert evaluate([],checks,opts)['passed'] is False
for bad in [(True,20,3),(0,20,3),(4,20,1),(2,0,2),(2,21,3),(1,10,9),(1,10,0)]:
    try:recipe(*bad)
    except ValueError:continue
    raise AssertionError(bad)
print('PASS 96 bench combinations and 7 invalid configurations')
