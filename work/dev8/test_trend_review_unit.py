from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import pen_preview as p
def pen(key,signal,visible=True):
    return dict(id=key,values=dict(visible=visible,color='#FF0000FF',source_id=signal,autoscale=False,min_y=1,max_y=10))
def review(rows,coverage=None):
    return p.trend_review(dict(revision='a'*32,trend=9,items=rows),coverage)
def codes(result):return sorted({x['code'] for x in result['findings']})
assert codes(review([]))==['empty_trend']
assert codes(review([pen(1,3),pen(2,3)]))==['repeated_source','same_visible_color']
assert codes(review([pen(1,3,False),pen(2,4,False)]))==['all_hidden']
x=pen(1,3)
x['values']['max_y']=1
assert codes(review([x]))==['invalid_axis']
coverage=dict(consumers=[dict(widget=9,signal=3,status='configured'),dict(widget=8,signal=6,status='disabled')])
assert not codes(review([pen(1,3)],coverage))
assert codes(review([pen(1,3),pen(2,4,False)],coverage))==['archive_no_direct_pin','reference_count_mismatch']
try:review([pen(1,3)],dict(consumers=[]))
except p.d.p.ToolError:pass
else:raise AssertionError('incorrect screen accepted')
rows=[pen(k,k+20) for k in range(1,9)]+[pen(9,21,False)]
coverage=dict(consumers=[dict(widget=9,signal=x['values']['source_id'],status='configured') for x in rows],
              signals=[dict(id=k+20,type='BOOL') for k in range(1,9)])
plan=review(rows,coverage)
assert plan['all_inputs_planned'] and [len(x['expected']) for x in plan['runtime_batches']]==[6,2]
assert plan['pen_inputs'][-1]==dict(pen=9,signal=21,batch_index=0,input_index=0)
assert plan['pen_inputs'][-2]==dict(pen=8,signal=28,batch_index=1,input_index=1)
coverage['signals'][1]['type']='STRING'
coverage['consumers'][2]['status']='disabled'
plan=review(rows,coverage)
assert not plan['all_inputs_planned'] and [x['reason'] for x in plan['skipped_pens']]==['unsupported_type','disabled']
assert not review(rows)['runtime_batches'] and not review([])['all_inputs_planned']
print('PASS hidden and duplicate pen mapping, disabled, unsupported and unchecked signals')
print('PASS color and signal conflicts, archives, manual ranges, hidden and missing pens')
rows[3]['values']['autoscale']=True
rows[4]['values']['max_y']=1
rows[8]['values'].update(min_y=-25,max_y=100)
evidence=[dict(signal=i+20,consumer=True,state='passed',passed=True,archive_id=i,evidence=dict(
    minimum=dict(value=-10,source_ms=10),maximum=dict(value=99,source_ms=20),unique_good=2)) for i in range(1,9)]
evidence[5].update(state='failed',passed=False)
evidence[5]['evidence']['issues']=['gap_over_limit']
evidence[6].update(state='failed',passed=False,evidence=dict(issues=['insufficient_good']))
coverage['snapshot']=dict(archive_sha256='a'*64,audit={},signals=evidence)
result=p.history(review(rows,coverage),dict(items=rows),coverage)
history=result['history']
pens=history['pens']
assert not history['all_archives_passed'] and history['outside_count']==3
assert pens[0]['outside']==['below','above'] and pens[0]['axis']=='outside'
assert pens[1]['state']=='unsupported_type' and pens[2]['state']=='disabled'
assert pens[3]['axis']=='auto' and pens[4]['axis']=='invalid' and pens[6]['axis']=='no_values'
assert pens[5]['state']=='failed' and not pens[5]['passed'] and pens[5]['issues']==['gap_over_limit']
assert pens[8]['axis']=='inside_observed' and not pens[8]['visible']
assert history['series'][0]==dict(archive_id=1,pens=[1,9])
assert 'observed_outside_axis' in codes(result) and 'archive_window_failed' in codes(result)
try:p.review('a'*32,9,None,None,snapshot={})
except p.d.p.ToolError:pass
else:raise AssertionError('expected screen check')
print('PASS pinned histories, partial evidence, distinct axis bounds per pen, no fallback to providers')
