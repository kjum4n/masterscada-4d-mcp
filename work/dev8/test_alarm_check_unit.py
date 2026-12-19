from pathlib import Path
import sys
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import runtime_online as a
def rule(label='A',severity=4):return a.AlarmExpectation(message=label,severity=severity)
def check(rows,partial=False):
    return a.compare_alarms([rule()],dict(records=[dict(message=k,severity=s,event=e) for k,s,e in rows],possibly_more=partial))
on=('A',4,'activated')
off=('A',4,'cleared')
wrong=('A',5,'activated')
assert check([on,off])['passed'] and check([on])['passed']
for rows,partial,status in [
    ([off],False,'clear_only'),([on],True,'incomplete_window'),([],True,'incomplete_window'),
    ([],False,'not_observed'),([('A',4,'other')],False,'not_observed'),
    ([wrong],True,'wrong_priority'),([wrong,on],False,'conflicting_priorities'),
    ([('a',4,'activated')],False,'not_observed')]:
    reply=check(rows,partial)
    assert not reply['passed'] and reply['checks'][0]['result']==status
many=check([('A',i,'activated') for i in range(30)]+[('Unselected',1,'activated')])
assert many['checks'][0]['severities_truncated'] and 'Unselected' not in str(many)
for choices in [[],[rule(),rule('a')],[rule(' A')],[rule('a\nb')],[rule(str(i)) for i in range(33)]]:
    with patch.object(a,'alarm_history',side_effect=AssertionError):
        try:a.alarm_check(choices,60,10,1)
        except a.ToolError:pass
        else:raise AssertionError('invalid selection')
with patch.object(a,'alarm_history',return_value=dict(connection='disconnected')):
    assert a.alarm_check([rule()],60,10,1)==dict(connection='disconnected')
print('PASS activation required, clipped pages, conflicts, duplicates, exact labels, outage and bounded results')
