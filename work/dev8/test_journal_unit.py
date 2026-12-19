"""Archive journal pagination, filters and CSV escaping with synthetic transitions."""
from pathlib import Path
from unittest.mock import patch
from datetime import datetime,timezone
import csv,io,os,sys,asyncio
from client import connect
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import runtime_online as a

def reject(**opts):
    try:a.alarm_journal(**opts)
    except a.ToolError:return
    raise AssertionError('invalid request')

def sample(text,delta,ack=False,op=1,level=5):
    return [op==1,text,level,now-delta,now-40,ack,op]
now=int(datetime.now(timezone.utc).timestamp()*1000)-500
profile=dict(project_id='lab',version='1')
batch=[sample('Насос',4),sample('насос',3,None),sample('НАСоС',2,True,2),
       sample('other',1,False,9),sample('x'*600+'Насос',2,False,1,10),sample('Насос',5,False,2,2)]
def observe(p,kind,query):
    return dict(a.identity(p),**query({}))
def read(**opts):return a.alarm_journal(**opts)
with patch.object(a,'profile',return_value=profile),patch.object(a,'state',return_value='test') as state,\
     patch.object(a,'observe',side_effect=observe),patch.object(a,'post',return_value=dict(recs=batch)) as post:
    for opts in [dict(min_severity=10,max_severity=9),dict(limit=0),dict(seconds=3601),dict(contains=' x'),
                 dict(contains='x\nz'),dict(contains='x'*129),dict(event='invalid'),dict(output='file')]:reject(**opts)
    assert not post.called
    opts=dict(contains='насос',limit=1,min_severity=5,max_severity=5)
    page=read(**opts)
    assert page['total']==3 and page['rows'][0]['event']=='cleared' and page['window']['examined']==6
    assert post.call_args.kwargs['filter']==''
    token=page['next_cursor']
    for change in [dict(output='csv'),dict(contains='other'),dict(acknowledged=True),dict(limit=3),dict(event='other')]:
        reject(**dict(opts,**change),cursor=token)
    nxt=read(**opts,cursor=token)
    assert nxt['rows'][0]['acknowledged'] is None and nxt['offset']==1
    reject(**opts,cursor=token)
    last=read(**opts,cursor=nxt['next_cursor'])
    assert not last['next_cursor'] and last['offset']==2 and post.call_count==1
    assert read(**opts,acknowledged=False)['total']==1
    assert read(**opts,acknowledged=True,event='cleared')['rows'][0]['duration_ms']==38
    assert read(event='other')['rows'][0]['update_type']==9
    clipped=read(contains='насос',min_severity=10)['rows'][0]
    assert clipped['message_truncated'] and len(clipped['message'])==512
    assert read(contains='.*')['total']==0
    messages=['=1+1','\t +42','-1','\ufeff @x','＝1','@cell','Текст, "кавычки";\nстрока']
    post.return_value=dict(recs=[sample(m,i) for i,m in enumerate(messages)])
    for output in ('csv','csv_ru'):
        parts=[]
        cursor=None
        while True:
            page=read(output=output,limit=2,cursor=cursor)
            assert page['header']==(not parts) and 'rows' not in page
            parts.append(page['csv'])
            cursor=page['next_cursor']
            if not cursor:break
        rows=list(csv.DictReader(io.StringIO(''.join(parts)),delimiter=';' if output=='csv_ru' else ','))
        assert len(rows)==len(messages) and all(x['message'].startswith("'") for x in rows[:-1])
        assert rows[-1]['message']==messages[-1].replace('\n',' ')
    post.return_value=dict(recs=batch*17)
    assert read(contains='absent')['window']['possibly_more']
    p=read(limit=1)
    state.return_value='changed'
    assert read(limit=1,cursor=p['next_cursor'])==dict(connection='runtime_restarted')
    reject(limit=1,cursor=p['next_cursor'])
async def check():
    os.environ.pop('MS4D_TRUSTED_TEST_HOST',None)
    async with connect(profile='runtime') as (_,call):
        await call('runtime_alarm_journal',contains=' ',error='invalid journal text')
        await call('runtime_alarm_journal',max_severity=-1,error='invalid journal limits')
if __name__=='__main__':
    asyncio.run(check())
    print('PASS journal transitions, ack tri-state, truncation, cursor filters, restart, safe CSV and stdio')
