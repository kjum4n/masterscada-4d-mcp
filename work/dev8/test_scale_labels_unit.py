from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import native_design as d
source=dict(id=1,name='Level',kind='MasterSCADA.Scale.AI',type='REAL',minimum=0,maximum=100,unit='m',
            values=dict(Lo=10,Hi=90),editable=True,enabled=dict(LoLo=False,Lo=True,Hi=True,HiHi=False),
            messages=dict(Lo='Low',Hi='High'),priorities=dict(Lo=450,Hi=550))
target=dict(source,id=2,name='Tank',values=dict(Lo=15,Hi=75),messages=dict(Lo='L',Hi='H'),priorities=dict(Lo=500,Hi=500))
def prepare(*targets,**kw):
    return d.prepare_scale_template(source,targets,['Hi'],**kw)
plain=prepare(target)
assert plain['edits'][0]['values']==dict(Hi=90)
prior=prepare(target,copy_priorities=True)
assert prior['edits'][0]['values']==dict(Hi=90,HiPriority=550)
labels=prepare(target,prefix_messages=True)
assert labels['edits'][0]['values']==dict(Hi=90,HiText='Tank / High')
both=prepare(target,dict(target,id=3,name='B'),copy_priorities=True,prefix_messages=True)
assert len(both['edits'])==2 and both['edits'][1]['values']==dict(Hi=90,HiText='B / High',HiPriority=550)
assert both['edits'][0]['expected']==dict(Hi=75,HiText='H',HiPriority=500)
for bad in (dict(name='tank'),dict(name=''),dict(name='A'*179),dict(name='{Tank}'),
            dict(name='Second',messages=dict(Hi='H',Lo='Tank / High'))):
    batch=prepare(target,dict(target,id=3,**bad),prefix_messages=True)
    assert batch['blocked'] and not batch['edits']
    assert batch['targets'][1]['issues']
assert 'duplicate_message' in prepare(target,dict(target,id=3),prefix_messages=True)['targets'][0]['issues']
assert not prepare(target,dict(target,id=3),copy_priorities=True)['blocked']
assert d.prepare_scale_template(dict(source,messages=dict(Lo='Low',Hi='')),[target],['Hi'],False,True)['blocked']
assert target['messages']['Hi']=='H'
print('PASS optional priorities, distinct messages, ignored fields and blocked collisions in selection')
