"""A regenerated edge ID is not a changed command target."""
import sys,asyncio
from client import entry,connect
sys.path.insert(0,str(entry.parent))
import native_inspect as i
def route(pin,value,command=False):
    return dict(terminal=pin,id=pin,widget=pin+1,name='Valve',direction='command' if command else 'display',
                signal=value,property='Designer.Font.Text',owner=4,signal_path=[dict(name='PV',type='Attribute')])
source=[route(1,21),route(2,22),route(3,23,True)]
swap=[route(1,22),route(2,21),source[2]]
def compare(rows,offset=0):return i.route_difference(source,rows,'after','before',9,offset,1)
assert compare([dict(x,id=100+x['id']) for x in source])['unchanged']==3
assert compare(swap)['display_restore_preview']['patches'][0]['signal']==21
assert compare(swap,1)['changes'][0]['terminal']==2 and not compare(swap,1)['more']
assert compare([*swap[:2],route(3,45,True)])['display_restore_preview'] is None
assert not compare([*source[:2],route(3,23)])['commands_unchanged']
assert compare([*source,route(4,24,True)])['command_changes']==1
assert compare(source[:2])['counts']==dict(removed=1)
assert compare([dict(source[0],owner=7),*source[1:]])['counts']==dict(metadata_changed=1)
for extra in (dict(direction='broken'),source[2]):
    q=compare(swap+[extra])
    assert not q['complete'] and q['commands_unchanged'] is None and q['display_restore_preview'] is None
async def run():
    async with connect(profile='review') as (_,call):
        await call('native_screen_route_diff',expected_revision='fixture',screen=1,depth=17,error='screen diff range')
asyncio.run(run())
print('PASS ID churn, target and direction edits, global counts across pages, command veto, stdio')
