from pathlib import Path
import sys,asyncio
sys.path[:0]=[str(Path(__file__).resolve().parents[2]/'outputs'),str(Path(__file__).resolve().parent)]
import native_design as d
from client import connect

def origin(terminal,signal):
    return dict(id=terminal+20,direction='display',widget=terminal+10,property='Designer.Layer.IsVisible',
        name='Widget',terminal=terminal,signal=signal,signal_name='Value',source=signal,target=terminal)
a,b=origin(1,3),origin(2,4)
button=dict(origin(5,6),direction='command')
first=d.DisplayPatch(terminal=1,current_signal=3,signal=4)
second=d.DisplayPatch(terminal=2,current_signal=4,signal=3)
rows=[a,b,button]
edits=[first,second]
plan=d.display_plan(rows,edits)
assert len(plan)==2
changed=[dict(origin(1,4),id=90),dict(origin(2,3),id=91),button]
d.verify_display_graph(rows,changed,plan)
def refused(f,*args):
    try:f(*args)
    except d.p.ToolError:return
    raise AssertionError('unsafe edit accepted')
for items,patches in [(rows,[first]),(rows,[first,first]),(rows+[a],edits),([a,dict(b,property='Designer.Font.Text')],edits),
                       ([a,dict(b,direction='command')],edits),([a,dict(b,signal=3)],edits)]:
    refused(d.display_plan,items,patches)
for graph in (rows,changed[:-1],changed[:-1]+[dict(button,signal=8)],changed+[button]):
    refused(d.verify_display_graph,rows,graph,plan)
summary=d.summarize([dict(kind='graphic',field='display_source',id=1)])
assert d.journal_entry(dict(revision='a'*32,parent=None,design_summary=summary))['changes']==1

async def run():
    async with connect() as (_,call):
        await call('native_display_swap_plan',expected_revision='a'*32,screen=1,patches=[],error='invalid IDs')
        await call('native_display_swap_plan',expected_revision='a'*32,screen=1,
                   patches=[first.model_dump()]*2,error='invalid IDs')
asyncio.run(run())
print('PASS display-only permutations, command integrity, drift, journal and stdio guard')
