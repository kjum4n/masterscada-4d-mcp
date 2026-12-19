import sys,asyncio
from client import connect,entry
sys.path.insert(0,str(entry.parent))
import native_inspect as n

def col(i,name='Rate'):return dict(kind='MsArchiveBindedColumn',name=name,link=i)
def report(*columns):return dict(report=6,sources=[dict(name='Readings',columns=list(columns))])
rule=n.DisplayColumn(source='Readings',column='Rate',widget=12,terminal=13,signal=9)
wire=dict(id=10,widget=12,terminal=13,direction='display',signal=9)
command=dict(wire,direction='command',id=11)
def check(rows,columns,expected=None):return n.compare_display_columns(rows,report(*columns),[rule] if expected is None else expected)
assert check([wire,command],[col(9)])['passed']
assert check([command],[col(9)])['checked'][0]['issues']==['missing_display']
assert check([wire],[col(None)])['checked'][0]['issues']==['unbound_column']
assert check([wire],[col(9),col(9)])['checked'][0]['issues']==['ambiguous_column']
assert check([wire,dict(wire,widget=14,id=17,signal=8)],[col(9)])['checked'][0]['issues']==['ambiguous_display']
assert check([wire],[dict(col(9),kind='StiDataColumn')])['checked'][0]['issues']==['missing_column']
assert not check([wire,dict(id=7,direction='broken')],[col(9)])['passed']
wrong=check([dict(wire,signal=5)],[col(5)])
assert not wrong['passed'] and wrong['checked'][0]['issues']==['wrong_column_signal','wrong_display_signal']
view=check([dict(wire,id=x,terminal=x+500) for x in range(1,21)],[col(9),col(4,'P')],[])
assert view['passed'] is None and view['columns'][0]['more'] and view['columns'][1]['state']=='not_displayed'
assert len(view['columns'][0]['connections'])==16 and view['columns'][0]['total_connections']==20
try:check([wire],[col(9)],[rule,rule])
except n.p.ToolError:pass
else:raise AssertionError('duplicate rules')
async def run():
    async with connect(profile='reports') as (_,call):
        await call('native_screen_report_check',expected_revision='test',screen=2,report=2,
                   expected=[rule.model_dump()],error='duplicate')
asyncio.run(run())
print('PASS exact display and archive column IDs, correlated errors, ambiguous wires, commands excluded and stdio')
