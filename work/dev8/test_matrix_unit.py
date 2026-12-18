"""Archive, integration, grouping and scheduler. Temporary SQLite only."""
import sys,sqlite3,tempfile,asyncio
from unittest.mock import patch
from pathlib import Path
from datetime import datetime,timezone,timedelta
from contextlib import closing
from client import connect
from smoke import verify_tools
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import matrix as m,report_clock as clock
p=m.p

def reject(f):
    try:f()
    except (p.ToolError,ValueError):return
    raise AssertionError('invalid request accepted')

step=m.Measure(label='Flow',unit='m3',op='flow',per='hour',method='step',max_gap_seconds=7200)
linear=step.model_copy(update={'method':'linear'})
def trial(points,method=linear,gaps=()):
    return m.integrate([(t*p.TICKS,v) for t,v in points],0,7200*p.TICKS,3600*p.TICKS,method,
                       [(x*p.TICKS,y*p.TICKS) for x,y in gaps])
points=[(-1800,0),(1800,4),(5400,8),(9000,12)]
tot,h=trial(points)
assert tot['value']==12 and tot['coverage']==1 and [x['value'] for x in h]==[4,8]
assert trial(points,step)[0]['value']==8
assert trial(points,linear.model_copy(update={'per':'minute'}))[0]['value']==720
assert trial(points,linear.model_copy(update={'per':'second'}))[0]['value']==43200
assert trial([(0,0),(7200,0)])[0]['value']==0
assert trial([(0,3),(3600,None),(7200,6)])[0]['value'] is None
assert trial(points,gaps=[(2000,2001)])[0]['coverage']==.5
assert trial(points,linear.model_copy(update={'max_gap_seconds':60}))[0]['value'] is None
assert trial([(3600,2),(5400,2)])[0]==dict(value=1.,coverage=.25,covered_seconds=1800)
reject(lambda:trial([(0,1),(0,2)]))

period=p.Period(kind='shift',date='2024-02-29',start='20:00',hours=8,offset_minutes=600)
assert clock.advance(period).start=='04:00' and clock.advance(period).date=='2024-03-01'
assert clock.advance(p.Period(kind='month',date='2024-12-01',offset_minutes=600)).date=='2025-01-01'
assert clock.advance(p.Period(kind='day',date='2024-02-28',offset_minutes=600)).date=='2024-02-29'
table=m.Matrix(name='Sheet',title='Night',measures=[linear,m.Measure(label='Avg',unit='kW',op='mean')],
    rows=[m.Equipment(group=g,name='Unit'+str(i),ids=[2*i+1,2*i+2]) for i,g in enumerate(['A','A','B'])])
form=m.Form(table=table,period=period)
m.validate(table)
for data in [dict(rows=[table.rows[0]]*2),dict(measures=[linear,linear]),dict(rows=[table.rows[i] for i in (0,2,1)]),
             dict(title='{bad}'),dict(measures=[step.model_copy(update={'method':None}),table.measures[1]])]:
    reject(lambda:m.validate(table.model_copy(update=data)))
start,end=p.bounds(period)
a=p.ticks(start)
old=m.store.lab
with tempfile.TemporaryDirectory() as temp:
    m.store.lab=Path(temp).resolve()
    try:
        lab=m.store.lab
        for d in ('archives','jobs'):(lab/d).mkdir()
        (lab/'current.txt').write_text('baseline')
        db=lab/'archives'/'bench.db'
        with closing(sqlite3.connect(db)) as con:
            con.executescript("""
            create table sys_props(name text,value text);
            insert into sys_props values('SchemeVersion','6'),('ProjectID2','bench');
            create table items(id integer,itemid integer,name text,type integer);
            create table data_raw(archive_itemid integer,layer integer,source_time integer,value real,status_code integer);
            create table skipped_data_regions(archive_itemid integer,layer integer,t_start integer,t_end integer);
            """)
            for i in range(1,7):
                con.execute('insert into items values(?,?,?,10)',(i,100+i,'signal'+str(i)))
                for j in range(9):
                    con.execute('insert into data_raw values(?,0,?,?,0)',(i,a+j*3600*p.TICKS,i))
            con.commit()
        result=m.pivot('bench',form)
        assert result['groups'][0]['values']==[32,3] and result['groups'][1]['values']==[40,6]
        assert result['total']['values']==[72,4] and not result['total']['partial']
        assert result['total']['buckets']==[[9,4]]*8
        req=m.print_request(result,'both')
        assert len(req['pivots'])==2 and req['pivots'][0]['totals']==[32,40,72]
        from io import BytesIO
        from openpyxl import load_workbook
        import matrix_files
        docs=matrix_files.create(req)
        assert docs['pdf'].startswith(b'%PDF-') and docs['pdf'].count(b'/Type /Page\n')==3
        sheets=load_workbook(BytesIO(docs['xlsx'])).worksheets
        assert len(sheets)==3 and [ws.cell(13,4).value for ws in sheets[1:]]==[72,4]
        assert [ws.cell(5,4).value for ws in sheets[1:]]==[9,4]
        assert sheets[0]['B10'].value==72 and sheets[0]['C10'].value==4
        job=clock.Job(archive='bench',form=form,delay_minutes=2)
        preview=clock.enable(job)
        assert not clock.keys()
        k=preview['id']
        reject(lambda:clock.enable(job,'bogus'))
        clock.enable(job,preview['plan_id'])
        at=end+timedelta(minutes=2)
        with patch.object(m,'render',return_value={'value':72}) as render:
            assert clock.run(k,at-timedelta(seconds=1))['status']=='waiting'
            assert clock.run(k,at)['status']=='generated'
            assert clock.run(k,at)['status']=='waiting'
            assert clock.run(k,at+timedelta(hours=8))['status']=='blocked'
            assert render.call_count==1
            assert clock.status(k)['schedules'][0]['count']==1
            assert clock.disable(k)['enabled'] is False
            assert clock.run(k,at)['status']=='disabled'
        # Preserve the cursor and bind the new snapshot to the original project and channels.
        clock.enable(job,clock.enable(job)['plan_id'])
        with closing(sqlite3.connect(db)) as con:
            con.execute("update items set itemid=88 where id=1")
            con.commit()
        assert 'channels changed' in clock.run(k,at+timedelta(hours=8))['error']
        clock.disable(k)
    finally:m.store.lab=old

async def main():
    async with connect() as (s,c):
        verify_tools((await s.list_tools()).tools)
        await c('native_matrix_test',expected_revision='x',anchor=2,form=form.model_dump(),error='Runtime disabled')
        await c('archive_matrix',archive='../db',form=form.model_dump(),error='archive key')
        if not old.exists():await c('report_schedule_status',error='Prepare the isolated')
asyncio.run(main())
print('PASS: integration and boundary clipping, equipment pivots, calendar, retries, project identity, stdio')
