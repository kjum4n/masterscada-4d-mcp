from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import native_design as d
source=dict(id=1,name='A',kind='MasterSCADA.Scale.AI',type='REAL',minimum=0,maximum=100,unit='m',editable=True,
            values=dict(LoLo=2,Lo=10,Hi=80,HiHi=90),enabled=dict(LoLo=True,Lo=True,Hi=True,HiHi=True))
target=dict(source,id=2,name='B',values=dict(LoLo=4,Lo=12,Hi=75,HiHi=85))
def transfer(*targets):
    return d.prepare_scale_template(source,targets,['Hi'])
ok=transfer(target)
assert ok['edits']==[dict(id=2,expected=dict(Hi=75),values=dict(Hi=80))]
assert not transfer(dict(source,id=2))['edits']
for row,issue in [
    (dict(target,editable=False),'not_editable'),
    (dict(target,unit='mm'),'different_unit'),
    (dict(target,minimum=-1),'different_range'),
    (dict(target,type='LREAL'),'different_type'),
    (dict(target,enabled=dict(target['enabled'],Hi=False)),'disabled'),
    (dict(target,values=dict(target['values'],HiHi=79)),'invalid_result')]:
    preview=transfer(target,dict(row,id=3))
    assert preview['blocked'] and not preview['edits'] and issue in preview['targets'][1]['issues']
for fields in ([],['Hi','Hi'],['Bad']):
    try:d.prepare_scale_template(source,[target],fields)
    except d.p.ToolError:pass
    else:raise AssertionError('duplicate or unknown field')
print('PASS matching scales, source fields, mixed-unit batch, range, disabled and intersecting thresholds')
