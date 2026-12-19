from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import native_workspace as m
def col(name,signal):
    return dict(name=name,link=signal,numeric=True,kind='MsArchiveBindedColumn')
doc=dict(report=17,sources=[dict(name='Flow',columns=[col('A',1),col('B',2),col('X',None),col('Y',3),col('Y',4),
            dict(col('Time',None),kind='StiDataColumn')])],components=[dict(text='{Flow.A}')])
expected=[m.ColumnBinding(source='Flow',column=k,signal=1) for k in ['A','B','X','Y','Z','Time']]
result=m.binding_check(doc,expected)
assert not result['passed'] and [x['state'] for x in result['checked']]==['match','wrong_signal','unbound','ambiguous','missing','unsupported']
a=m.ColumnMove(source='Flow',column='A',signal=2,current_signal=1)
b=m.ColumnMove(source='Flow',column='B',signal=1,current_signal=2)
predicted=m.predicted_columns(doc,[a,b])
assert predicted['components']==doc['components'] and m.binding_check(predicted,[a,b])['passed']
assert not m.binding_check(doc,[a,b])['passed']
for moves in [[a],[a,a,b,b],[a,b.model_copy(update=dict(source='Other'))],
              [a.model_copy(update=dict(column='B')),b.model_copy(update=dict(column='A'))]]:
    try:m.predicted_columns(doc,moves)
    except m.p.ToolError:pass
    else:raise AssertionError('unauthorized column move')
print('PASS expected columns, ambiguous, unsupported, unbound, crossed, stale and mixed-source changes')
