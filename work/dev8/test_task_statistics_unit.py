from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import runtime_online as a

def row(key,count,errors=0,**kwargs):
    return dict(taskId=key,code=0.0,count=count,errors=errors,period=100,maxWorkTime=120,**kwargs)
def parse(ms,*rows):return a.parse_tasks(dict(serverTime=ms,tasks=list(rows)))
begin=parse(1000,row(1,10),row(2,4),row(3,1),row(4,1),row(6,1),row(7,8),row(8,7,3))
end=parse(2000,row(1,19,2,message='ignored'),row(2,3),row(3,1),dict(taskId=4,code=1),row(5,1),row(7,None),row(8,10,1))
result=a.task_window(begin,end)
assert [r['observation'] for r in result['tasks']]==['advancing','counter_reset','unchanged','unavailable',
     'appeared','missing','unknown','counter_reset']
task=result['tasks'][0]
assert task['cycle_delta']==9 and task['error_delta']==2 and task['peak_above_period'] and task['memory_bytes'] is None
assert 'ignored' not in str(result)
for rows in ([row(1,1),row(1,2)],[row(True,1)],[row(1,2.2)],[dict(row(1,2),code=0.5)],[row(1,-1)],[row(1,2,memory=float('inf'))]):
    try:parse(1000,*rows)
    except a.Fault:pass
    else:raise AssertionError('unexpected task record')
try:a.task_window(end,begin)
except a.Fault:pass
else:raise AssertionError('clock moved backwards')
print('PASS cycle and error deltas, missing and new tasks, reset, non-finite data and clocks')
