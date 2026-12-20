"""Explicit owner expectations never cause command rewiring."""
import asyncio,sys
from client import entry,connect
sys.path.insert(0,str(entry.parent))
import native_inspect as i

def row(widget,owner,signal,field='Rate',direction='display',prop='Designer.Font.Text'):
    return dict(widget=widget,name='Lamp',owner=owner,signal=signal,terminal=widget+100,
                signal_path=[dict(type='Attribute',name=field)],direction=direction,property=prop)
groups=[i.ScreenOwner(owner=10,widgets=[1]),i.ScreenOwner(owner=20,widgets=[2]),i.ScreenOwner(owner=30,widgets=[3])]
index=i.owner_index(groups)
def review(rows):return i.owner_review(rows,index,'fixture',9)
ok=[row(1,10,41),row(2,20,42),row(3,30,43)]
assert review(ok)['passed']
crossed=[row(1,20,42),row(2,30,43),row(3,10,41)]
preview=review(crossed)['display_swap_preview']
assert [x['signal'] for x in preview['patches']]==[41,42,43]
for sample in [crossed[1:],crossed+[dict(direction='broken')],crossed+[crossed[0]],
               [dict(crossed[0],owner=None),*crossed[1:]],
               [row(1,20,42,direction='command'),*crossed[1:]],
               [row(1,20,42,field='Other'),*crossed[1:]],
               [row(1,20,42,prop='Unsupported'),*crossed[1:]]]:
    rejected=review(sample)
    assert not rejected['passed'] and rejected['display_swap_preview'] is None
async def run():
    async with connect(profile='review') as (_,call):
        await call('native_screen_owner_check',expected_revision='fixture',screen=1,
                   groups=[dict(owner=1,widgets=[2]),dict(owner=2,widgets=[2])],error='distinct widgets')
asyncio.run(run())
print('PASS grouped equipment checks, closed permutation, commands and ambiguity veto, stdio')
