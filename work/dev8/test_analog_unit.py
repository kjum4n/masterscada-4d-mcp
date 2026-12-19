from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import native_design as d
test=dict(id=1,kind='MasterSCADA.Scale.AI',minimum=0,maximum=100,editable=True,
          enabled=dict(LoLo=True,Lo=True,Hi=True,HiHi=True),values=dict(LoLo=5,Lo=10,Hi=70,HiHi=90))
assert not d.scale_issues(test)
assert d.scale_issues(dict(test,minimum=120))==['invalid_range']
assert d.scale_issues(dict(test,values=dict(test['values'],Hi=None)))==['missing_Hi']
assert d.scale_issues(dict(test,values=dict(test['values'],LoLo=-1)))==['outside_LoLo']
edit=d.ScaleEdit(id=1,expected=dict(Hi=70,Lo=10),values=dict(Hi=60,Lo=20))
predicted,changes,jobs=d.scale_prediction([test],[edit])
assert len(changes)==2 and predicted[0]['values']['Lo']==20 and test['values']['Lo']==10
assert jobs==[dict(id=1,values=dict(Hi=60,Lo=20))]
summary=d.summarize(changes)
assert d.journal_entry(dict(revision='c'*32,parent=None,design_summary=summary))['changes']==2
assert d.scale_prediction(predicted,[edit.model_copy(update=dict(expected=edit.values))])[1]==[]
for row,patch in [(dict(test,editable=False),edit),(dict(test,enabled=dict(test['enabled'],Hi=False)),edit),
    (test,edit.model_copy(update=dict(values=dict(Hi=20,Lo=20)))),
    (test,edit.model_copy(update=dict(values=dict(Hi=70)))),
    (test,edit.model_copy(update=dict(expected=dict(Hi=69,Lo=10))))]:
    try:d.scale_prediction([row],[patch])
    except d.p.ToolError:pass
    else:raise AssertionError('unsafe scale change accepted')
print('PASS fixed scale ordering, disabled/dynamic rejection, stale input and summary')
