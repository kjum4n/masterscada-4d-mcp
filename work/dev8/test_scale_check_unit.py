from pathlib import Path
import sys
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import runtime_online as a
item=a.ScaleExpectation(id=1,type='REAL',thresholds=dict(Lo=10,Hi=80),active_fields=['Hi'])
def rec(v,quality='unknown',encoding='implicit_zero'):
    return dict(value=v,quality=quality,status_encoding=encoding)
def review(tolerance=0,**kw):
    return a.review_scale(item,dict(state='observed',scale=kw),tolerance)
fields=dict(Lo=rec(10),Hi=rec(80),ActiveHi=rec(False))
assert review(**fields)['outcome']=='match'
assert review(**dict(fields,ActiveHi=rec(True)))['outcome']=='match'
assert review(**dict(fields,Hi=rec(80.1)))['outcome']=='different'
assert review(0.2,**dict(fields,Hi=rec(80.1)))['outcome']=='match'
assert review(**dict(fields,Hi=rec(80,'nonzero','explicit')))['outcome']=='incomplete'
assert review(**dict(fields,Hi=rec(80,'unknown','unknown')))['outcome']=='incomplete'
assert review(**dict(fields,LoLo=rec(1)))['outcome']=='different'
assert review(Lo=rec(10),Hi=rec(80))['outcome']=='incomplete'
with patch.object(a,'profile',return_value={'tags':{'A':[1,'REAL']}}),patch.object(a,'scale_read',return_value=dict(connection='disconnected')) as read:
    for tag,expected in [('B',item),('A',item.model_copy(update=dict(active_fields=['LoLo']))),
                         ('A',item.model_copy(update=dict(type='LREAL'))),('A',item.model_copy(update=dict(id=2)))]:
        try:a.scale_check({tag:expected},1,0)
        except a.ToolError:pass
        else:raise AssertionError('unexpected scale accepted')
    read.assert_not_called()
    assert a.scale_check({'A':item},1,0)==dict(connection='disconnected')
print('PASS threshold match, tolerance, active field presence, missing or nonzero status, mismatched IDs and offline handling')
