from unittest.mock import patch
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import periods as p
rule=p.ProcessingRule(column=1,signal=2,op='flow',method='step',per='minute',bad_as_null=True)
settings=dict(mode='Periodic',aggregate='Integral',integration_method='LeftRectangle',divisor=60,bad_as_null=True)
assert p.expected_settings(rule)==settings
row=dict(column=1,id=2,type='REAL',settings=settings)
def check(*rows,rule=rule,truncated=False):
    src=dict(revision='a',report=5,signals=rows,truncated=truncated)
    with patch.object(p,'native',return_value=src):
        return p.processing_check('a',5,[rule])['checks'][0]['issues']
assert not check(row) and not check(row,truncated=True)
assert check(truncated=True)==['outside_selection_or_missing'] and check()==['missing_column']
assert check(row,row)==['ambiguous_column']
assert check(dict(row,type='BOOL',id=3))==['signal_mismatch','unsupported_type']
assert check(dict(row,settings=dict(settings,divisor=3600)))==['wrong_divisor']
assert check(dict(row,settings=dict(settings,mode=None)))==['unknown_mode']
assert check(dict(row,settings=dict(settings,bad_as_null=1)))==['wrong_bad_as_null']
for op,agg in [('mean','Average'),('sum','Sum'),('counter','Delta')]:
    expected=p.ProcessingRule(column=1,signal=2,op=op)
    assert not check(dict(row,settings=dict(settings,aggregate=agg,divisor=0)),rule=expected)
with patch.object(p,'native',side_effect=AssertionError):
    for rules in [[],[rule,rule],[rule.model_copy(update=dict(method=None))],[rule.model_copy(update=dict(op='mean'))]]:
        try:p.processing_check('a',5,rules)
        except p.ToolError:pass
        else:raise AssertionError('invalid request')
import native_workspace as w
from pydantic import ValidationError
item=dict(column=1,signal=2,method='linear',per='hour',current_method='LeftRectangle',current_divisor=60)
edit=w.FlowSetting(**item)
source=dict(signals=[row],truncated=False)
updated,commands,changed=w.predict_flow(source,[edit])
assert len(commands)==len(changed)==1 and source['signals'][0]['settings']['divisor']==60
assert updated['signals'][0]['settings']==dict(settings,divisor=3600,integration_method='Trapezium')
assert not w.predict_flow(updated,[w.FlowSetting(**dict(item,current_method='Trapezium',current_divisor=3600))])[2]
for change in [dict(column=88),dict(signal=3),dict(per='week'),dict(current_divisor=-1),dict(current_divisor=0),
               dict(current_method='Trapezium'),dict(method='spline')]:
    try:w.predict_flow(source,[w.FlowSetting(**dict(item,**change))])
    except (p.ToolError,ValidationError):pass
    else:raise AssertionError('invalid settings')
for test in [dict(source,truncated=True),dict(source,signals=[row,row]),
             dict(source,signals=[dict(row,settings=dict(settings,aggregate='Average'))])]:
    try:w.predict_flow(test,[edit])
    except p.ToolError:pass
    else:raise AssertionError('unsupported source')
print('PASS integral preflight, original settings unchanged, predicted no-op, invalid divisor and non-flow column')
print('PASS processing checks, hidden defaults, selection cap, duplicate IDs, missing data and preflight')
