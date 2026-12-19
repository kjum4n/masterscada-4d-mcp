import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import modbus_map as m
channel='MasterSCADA.System.Channel'
module='MasterSCADA.System.IOModule'
parents=[(1,module,None),(2,module+'Type',None),(3,'GroupItem',1),(4,channel,3),(5,channel,1),(6,channel,2)]
def settings(i,value,typ='REAL',region='HOLDING_REGISTERS'):
    return [(i,'Address',value),(i,'Region',region),(i,'DataType',typ)]
props=settings(4,'10')+settings(5,'11','INT')+settings(6,'10')
def report(data=props,owner=1,include=False,tree=parents):
    return m.map_report(m.module_maps(tree,data),owner,include,False,0,1)
first=report(owner=None)
assert first['module_type_count']==1 and first['module_count']==1 and not first['more']
assert report(owner=None,include=True)['more']
assert report()['complete'] and not report()['passed'] and report()['audit']['counts']==dict(overlap=1)
assert report(owner=2,include=True)['passed']
fixed=settings(4,'10')+settings(5,'0xC')
assert report(fixed)['passed']
for rows in [props+[(4,'Address','11')],settings(4,None)+settings(5,'12'),settings(4,'bad')+settings(5,'12'),
             settings(4,'10')+settings(5,'12','BOOL'),settings(4,'10')]:
    result=report(rows)
    assert not result['complete'] and not result['passed'] and len(result['skipped'])==1
loop=parents+[(7,channel,8),(8,'GroupItem',8)]
assert report(props+settings(7,'10'),tree=loop)['unresolved_owners']==1
try:report(owner=2)
except m.ToolError:pass
else:raise AssertionError('implicit template access')
print('PASS native module boundaries, group ownership, type exclusion, missing literals, collisions and owner loops')