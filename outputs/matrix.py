"""Multi-channel reports for local editor snapshots and closed SQLite archives."""
from collections import OrderedDict
from hashlib import sha256
from math import fsum,isfinite
from typing import Literal
from datetime import datetime
import json,os
from pydantic import Field,StrictInt
if __package__:from . import periods as p
else:import periods as p
store,n,check=p.store,p.n,p.check
T=p.TICKS

class Measure(p.Strict):
    label:str=Field(min_length=1,max_length=18)
    unit:str=Field(min_length=1,max_length=8,description='Result unit, e.g. m³ for an m³/h flow')
    op:Literal['mean','sum','counter','flow']
    per:Literal['second','minute','hour']|None=None
    method:Literal['step','linear']|None=None
    max_gap_seconds:StrictInt|None=Field(default=None,ge=1,le=86400)

class Equipment(p.Strict):
    group:str=Field(min_length=1,max_length=32)
    name:str=Field(min_length=1,max_length=20)
    ids:list[StrictInt]=Field(min_length=1,max_length=4,description='One source per measure, in order. Native: archive column IDs, or numeric parameter IDs only in object_signals mode. Archive: archive_id values.')

class Matrix(p.Strict):
    name:str
    title:str=Field(min_length=1,max_length=48)
    measures:list[Measure]=Field(min_length=1,max_length=4)
    rows:list[Equipment]=Field(min_length=1,max_length=12)

class Form(p.Strict):
    table:Matrix
    period:p.Period

def signature(data):
    return sha256(json.dumps(data,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()

def validate(table):
    p.reports.path([table.name])
    def label(s):
        check(s==s.strip() and not s.startswith(('=','-','+','@')) and
              all(c.isprintable() and c not in '{}<>\\' for c in s),'plain text labels required')
        return s.casefold()
    label(table.title)
    check(len({label(m.label) for m in table.measures})==len(table.measures),'duplicate measure')
    for m in table.measures:
        label(m.unit)
        opts=(m.per,m.method,m.max_gap_seconds)
        check(all(opts) if m.op=='flow' else not any(opts),'flow requires per, method and max_gap_seconds; only flow has these options')
    groups=set()
    prev=None
    used=set()
    seen=set()
    for r in table.rows:
        k=label(r.group)
        check(k==prev or k not in groups,'keep equipment groups contiguous')
        groups.add(k);prev=k
        pair=(k,label(r.name))
        check(pair not in seen,'duplicate equipment in group')
        seen.add(pair)
        check(len(r.ids)==len(table.measures),'one ID per measure')
        for i in r.ids:
            check(0<i<2**63 and i not in used,'invalid or duplicate source')
            used.add(i)

def seconds(m):
    return {'hour':3600,'minute':60,'second':1,None:0}[m.per]

def editor_spec(form):
    t=form.table
    validate(t)
    check(2<=len(t.rows)*len(t.measures)<=8 and len(t.rows)<=4,'native A4 layout: 2..8 channels, up to 4 machines')
    a,b=p.bounds(form.period)
    check(a.utcoffset()==datetime.now().astimezone().utcoffset(),'use local UTC offset in editor')
    return dict(name=t.name,title=t.title,kind=form.period.kind,start=a.replace(tzinfo=None).isoformat(),end=b.replace(tzinfo=None).isoformat(),
        rows=[r.model_dump() for r in t.rows],measures=[dict(label=m.label,unit=m.unit,op=m.op,seconds=seconds(m),method=m.method) for m in t.measures])

def direct_sources(result,anchor,table):
    sources=result['sources']
    data=result['matrix']
    ids=[i for row in table.rows for i in row.ids]
    check(data['parameters']==ids and [s['id'] for s in sources]==ids and
          len(data['columns'])==len(set(data['columns']))==len(ids),'direct parameter mismatch')
    lines=[]
    k=0
    for row in table.rows:
        owners=set()
        for measure in table.measures:
            source=sources[k]
            owners.add(source['owner'])
            active=source.get('enabled')
            status=('disabled' if active is False else 'unknown' if active is not True else
                    'configured' if source.get('archive_template') else 'no_template')
            lines.append(dict(source,group=row.group,equipment=row.name,measure=measure.label,
                              column=data['columns'][k],archiving=status))
            k+=1
        check(len(owners)==1,'mixed equipment in one matrix row')
    return dict(data,source_mode='object_signals',owner=anchor,sources=lines,
                archiving_enabled=all(s.get('enabled') is True for s in lines),
                node_default_ids=[s['id'] for s in lines if s['archiving']=='no_template'],
                archiving_configured=all(s['archiving']=='configured' for s in lines),
                scope='Offline report definition only. Archive settings are unchanged. Runtime data availability is not verified.')

def native(action,revision,anchor,form,plan_id=None,source_mode='archive_columns'):
    check(source_mode in ('archive_columns','object_signals'),'invalid matrix source mode')
    check(0<anchor<2**63,'invalid anchor')
    request=dict(anchor=anchor,spec=editor_spec(form),object_signals=source_mode=='object_signals')
    with store.editor_lock():
        h=n.head()
        check(h['revision']==revision,'stale native revision')
        token=signature([store.VERSION,h['files'],revision,anchor,source_mode,form.model_dump()])
        if action=='apply':check(plan_id==token,'plan mismatch')
        with n.scratch(n.directory(revision),h['files']) as job:
            def run(verify):
                return store.invoke(job,'native',dict(job=job,matrix=dict(request,verify=verify)))
            a=run(action=='read')
            result=direct_sources(a['result'],anchor,form.table) if request['object_signals'] else a['result']
            saved=False
            if a['created']:
                check(action!='read' and run(True)==dict(a,created=False),'matrix readback mismatch')
                if action=='apply':
                    n.publish(job,h['rows'],revision)
                    saved=True
            return dict(revision=job if saved else revision,saved=saved,verified=True,plan_id=token,
                        action='create' if a['created'] else 'unchanged',**result)

def integrate(points,start,end,width,measure,gaps):
    """Clip every consecutive pair in FILETIME ticks. Never extrapolate or bridge a bad sample."""
    k=(end-start)//width
    values=[[] for _ in range(k)]
    covered=[0]*k
    longest=measure.max_gap_seconds*T
    skipped=sorted(gaps)
    cursor=0
    for (a,x),(b,y) in zip(points,points[1:]):
        check(a<b,'ambiguous sample times')
        left=max(a,start);right=min(b,end)
        if left>=right or b-a>longest or x is None or y is None:continue
        while cursor<len(skipped) and skipped[cursor][1]<=a:cursor+=1
        if cursor<len(skipped) and skipped[cursor][0]<b:continue
        while left<right:
            i=(left-start)//width
            stop=min(right,start+(i+1)*width)
            avg=x if measure.method=='step' else x+(y-x)*(((left-a)+(stop-a))/(2*(b-a)))
            values[i].append(avg*((stop-left)/T)/seconds(measure))
            covered[i]+=stop-left
            left=stop
    def item(result,span,duration):
        return dict(value=result if span else None,covered_seconds=span/T,coverage=span/duration)
    return (item(fsum(fsum(v) for v in values),sum(covered),end-start),
            [item(fsum(v),span,width) for v,span in zip(values,covered)])

def channel(db,key,measure,start,end,width,budget):
    meta=db.execute('select itemid,substr(name,1,160),type from items where id=?',(key,)).fetchone()
    check(meta and isinstance(meta[0],int),'unknown archive ID')
    pad=measure.max_gap_seconds*T if measure.op=='flow' else 0
    data=db.execute("""select source_time,value,status_code from data_raw where archive_itemid=?
            and layer=0 and source_time>=? and source_time<? order by source_time limit ?""",
            (key,start-pad,end+pad+(1 if pad else 0),budget[0]+1))
    points=[]; count=0;bad=0
    buckets=[[] for _ in range((end-start)//width)]
    for t,v,status in data:
        budget[0]-=1
        check(budget[0]>=0,'matrix limit 500000 samples incl. boundary samples')
        check(type(t) is int and (not points or points[-1][0]<t),'duplicate or invalid sample time')
        x=v if status==0 and type(v) in (int,float) and isfinite(v) and abs(v)<=1e15 else None
        points.append((t,x))
        if start<=t<end:
            count+=1
            bad+=int(x is None)
            buckets[(t-start)//width].append((t,x))
    gaps=db.execute("""select t_start,t_end from skipped_data_regions where archive_itemid=?
        and layer=0 and t_start<? and t_end>=? limit 1001""",(key,end+pad,start-pad)).fetchall()
    check(len(gaps)<=1000 and all(type(a) is type(b) is int and a<=b for a,b in gaps),'invalid skipped regions')
    n_gaps=sum(a<end and b>=start for a,b in gaps)
    flags=[]
    if bad:flags.append('bad_samples')
    if n_gaps:flags.append('skipped_regions')
    if measure.op=='flow':
        total,series=integrate(points,start,end,width,measure,gaps)
        if total['coverage']<1:flags.append('partial_coverage')
    else:
        def stat(samples,skips):
            z=p.summary(samples,skips)
            return dict(value=z[measure.op],valid=z['valid'],decreases=z['decreases'])
        total=stat(points,n_gaps)
        series=[stat(rows,sum(u<start+(i+1)*width and v>=start+i*width for u,v in gaps)) for i,rows in enumerate(buckets)]
        if any(not s['valid'] for s in series):flags.append('empty_buckets')
        if measure.op=='counter' and total['decreases']:flags.append('counter_decrease')
    if total['value'] is None:flags.append('unavailable')
    return dict(archive_id=key,parameter=meta[0],name=meta[1],type=meta[2],samples=count,bad=bad,gaps=n_gaps,
                warnings=flags,total=total,buckets=series)

def rollup(rows,measures):
    def combine(cells,j):
        xs=[c['value'] for c in cells]
        if None in xs:return None
        return fsum(xs)/len(xs) if measures[j].op=='mean' else fsum(xs)
    totals=[combine([r['channels'][j]['total'] for r in rows],j) for j in range(len(measures))]
    series=[[combine([r['channels'][j]['buckets'][i] for r in rows],j) for j in range(len(measures))]
            for i in range(len(rows[0]['channels'][0]['buckets']))]
    return dict(values=totals,buckets=series,partial=any(c['warnings'] for r in rows for c in r['channels']))

class LiveEquipment(p.Strict):
    group:str=Field(min_length=1,max_length=32)
    name:str=Field(min_length=1,max_length=20)
    tags:list[str]=Field(min_length=1,max_length=4)

def live_channel(alias,state,points,m,start,end,width):
    from collections import Counter
    stamps=Counter(x['source_ms'] for x in points)
    data=[]
    flags=[]
    for x in points:
        t=x['source_ms']
        check(start<=t<=end,'sample outside report window')
        if m.op!='flow' and t==end:continue
        v=x['value']
        value=v if (x['quality']=='good' and type(v) in (int,float) and isfinite(v)
                    and abs(v)<=1e15 and stamps[t]==1) else None
        if not data or data[-1][0]!=t:data.append((t,value))
    invalid=sum(x is None for _,x in data)
    if state!='indexed':flags.append(state)
    if invalid:flags.append('invalid_samples')
    if any(n>1 for n in stamps.values()):flags.append('duplicate_timestamp')
    if m.op=='flow':
        tick=T//1000
        total,buckets=integrate([((t-start)*tick,x) for t,x in data],0,(end-start)*tick,width*tick,m,[])
        if total['coverage']<1:flags.append('partial_coverage')
    else:
        def stat(values):
            out=p.summary(values)
            return dict(value=out[m.op],valid=out['valid'],decreases=out['decreases'])
        total=stat(data)
        series=[[] for _ in range((end-start)//width)]
        for t,x in data:series[(t-start)//width].append((t,x))
        buckets=[stat(values) for values in series]
        if m.op=='counter' and total['decreases']:flags.append('counter_decrease')
    if any(b['value'] is None for b in buckets):flags.append('empty_buckets')
    if total['value'] is None:flags.append('unavailable')
    return dict(alias=alias,index_state=state,records=len(points),invalid_times=invalid,
                warnings=flags,total=total,buckets=buckets)

def live_summary(rows,measures):
    groups=OrderedDict()
    for row in rows:
        key=row['group'].casefold()
        groups.setdefault(key,[]).append(row)
    return dict(rows=rows,groups=[dict(group=items[0]['group'],**rollup(items,measures)) for items in groups.values()],
                overall=rollup(rows,measures))

def live_preview(measures,equipment,seconds,interval_seconds,output='data',end_ms=None):
    check(output in ('data','xlsx','pdf','both'),'invalid report format')
    if __package__:from . import runtime_online as api
    else:import runtime_online as api
    profile=api.profile()
    check(1<=len(measures)<=4 and 1<=len(equipment)<=6,'select 1..4 measures and 1..6 rows')
    tags=[t for r in equipment for t in r.tags]
    check(1<=len(tags)<=6 and len(set(tags))==len(tags) and
        all(t in profile['tags'] and profile['tags'][t][1]!='BOOL' for t in tags),'select 1..6 distinct approved numeric aliases')
    check(1<=interval_seconds<=seconds<=300 and seconds%interval_seconds==0
        and seconds//interval_seconds<=20,'select 1..20 equal whole-second intervals in 300 seconds')
    table=Matrix(name='Preview',title='Preview',measures=measures,rows=[
        Equipment(group=r.group,name=r.name,ids=[profile['tags'][t][0] for t in r.tags]) for r in equipment])
    validate(table)
    def query(args):
        now,info=api.archive_index(profile,tags,args)
        end=api.archive_end(end_ms,now,seconds)
        start=end-seconds*1000
        width=interval_seconds*1000
        rows=[]
        for r in equipment:
            channels=[]
            for tag,m in zip(r.tags,measures,strict=True):
                record,meta=info[tag]
                points=[]
                if record['state']=='indexed':
                    lo,hi=max(start,record['first_ms']),min(end,record['last_ms'])
                    if lo<=hi:points,_=api.raw_points(args,meta,record['type'],lo,hi,True)
                channel=live_channel(tag,record['state'],points,m,start,end,width)
                channel.update(api.sample_evidence(points))
                channels.append(channel)
            rows.append(dict(group=r.group,name=r.name,channels=channels,values=[c['total']['value'] for c in channels]))
        return dict(start_ms=start,end_ms=end,start_utc=api.instant(start),end_utc=api.instant(end),
                    measures=[m.model_dump(exclude_none=True) for m in measures],
                    intervals=[dict(start_ms=t,end_ms=t+width) for t in range(start,end,width)],
                    **live_summary(rows,measures),
                    scope='Half-open intervals. Flow uses covered spans only with in-window endpoints. No skipped-region metadata. Means weighted equally by equipment. Counter differences require two valid points per cell. No Stimulsoft execution.')
    result=api.observe(profile,None,query)
    if output!='data' and result['connection']=='connected':
        result['files']=inline_matrix(result,output)
    return result

def inline_matrix(result,output):
    from base64 import b64encode
    from datetime import timezone
    if __package__:from . import matrix_files
    else:import matrix_files
    check(any(x['total']['value'] is not None for row in result['rows'] for x in row['channels']),
          'no usable data for this period')
    def stamp(ms):return datetime.fromtimestamp(ms/1000,timezone.utc).strftime('%H:%M:%S.%f')[:-3]
    payload=dict(title='Сводка по оборудованию',start=result['start_utc'],end_exclusive=result['end_utc'],
                 labels=[stamp(i['start_ms']) for i in result['intervals']],
                 measures=result['measures'],rows=result['rows'],total=result['overall'],
                 groups=[dict(g,name=g['group']) for g in result['groups']])
    request=print_request(payload,output,live=True)
    data=matrix_files.create(request)
    check(sum(map(len,data.values()))<=524288,'inline report too large')
    return {k:dict(size=len(raw),sha256=sha256(raw).hexdigest(),base64=b64encode(raw).decode('ascii'))
            for k,raw in data.items()}


def pivot_data(db,form):
    validate(form.table)
    a,b=p.bounds(form.period)
    start,end=p.ticks(a),p.ticks(b)
    width=(86400 if form.period.kind=='month' else 3600)*T
    labels=[(a+p.timedelta(seconds=i*width//T)).strftime('%d.%m' if form.period.kind=='month' else '%H:%M')
            for i in range((end-start)//width)]
    measures=form.table.measures
    def read(db):
        budget=[500000]
        groups=OrderedDict()
        all_rows=[]
        for r in form.table.rows:
            cs=[channel(db,key,m,start,end,width,budget) for key,m in zip(r.ids,measures)]
            row=dict(name=r.name,group=r.group,channels=cs,values=[c['total']['value'] for c in cs])
            groups.setdefault(r.group.casefold(),[]).append(row)
            all_rows.append(row)
        return dict(name=form.table.name,title=form.table.title,measures=[m.model_dump() for m in measures],
            start=a.isoformat(),end_exclusive=b.isoformat(),labels=labels,kind=form.period.kind,rows=all_rows,
            groups=[dict(name=rs[0]['group'],**rollup(rs,measures)) for rs in groups.values()],total=rollup(all_rows,measures))
    return read(db)

def pivot(key,form):
    result=p.archive_read(p.archive_file(key),lambda db:pivot_data(db,form))
    result['report_id']=signature([store.VERSION,form.model_dump(),result['archive_sha256']])
    return result

class FieldMeasure(Measure):
    field:str=Field(pattern=r'^[A-Za-zА-Яа-яЁё_][A-Za-zА-Яа-яЁё_0-9]{0,63}$')

class InstanceRow(p.Strict):
    instance_id:StrictInt=Field(gt=0,lt=2**63)
    group:str=Field(min_length=1,max_length=32)
    name:str=Field(min_length=1,max_length=20)

class InstanceTable(p.Strict):
    name:str
    title:str=Field(min_length=1,max_length=48)
    measures:list[FieldMeasure]=Field(min_length=1,max_length=4)
    rows:list[InstanceRow]=Field(min_length=1,max_length=12)

def instance_pivot(key,archive_sha256,table,period):
    check(len({r.instance_id for r in table.rows})==len(table.rows),'duplicate instance')
    check(len({v.field for v in table.measures})==len(table.measures),'duplicate field')
    path=p.archive_file(key)
    check(len(archive_sha256)==64,'expected archive SHA256')
    def read(db):
        check(any(c[1].lower()=='path' for c in db.execute('pragma table_info(items)')),'archive lacks field paths')
        equipment=[]
        for row in table.rows:
            ids=[]
            for v in table.measures:
                found=db.execute('select id from items where itemid=? and path=? collate binary limit 2',
                                 (row.instance_id,v.field)).fetchall()
                check(len(found)==1 and type(found[0][0]) is int and found[0][0]>0,
                      f'expected a unique archive key for {row.instance_id}.{v.field}')
                item=found[0][0]
                check(len(db.execute('select id from items where id=? limit 2',(item,)).fetchall())==1,
                      'duplicate archive ID')
                ids.append(item)
            equipment.append(Equipment(group=row.group,name=row.name,ids=ids))
        measures=[Measure(**v.model_dump(exclude={'field'})) for v in table.measures]
        form=Form(period=period,table=Matrix(name=table.name,title=table.title,measures=measures,rows=equipment))
        return dict(pivot_data(db,form),form=form.model_dump())
    result=p.archive_read(path,read)
    check(result['archive_sha256']==archive_sha256,'archive changed')
    result['report_id']=signature([store.VERSION,result['form'],archive_sha256])
    result['fields']=[m.field for m in table.measures]
    return result

def fixture(spec):
    tags=[dict(name='ScanNo',type='INT',value='0')]
    code=['ScanNo := ScanNo + 1;']
    for i in range(len(spec['measures'])*len(spec['rows'])):
        name=f'Point{i+1:02d}'
        tags.append(dict(name=name,type='REAL',value='0'))
        code.append(f'{name} := {name} + {i+1}.0;')
    pins=[dict(name=t['name'],direction='output',type=t['type'],initial='0') for t in tags]
    return dict(steps=[dict(op='isolate_example'),dict(op='object',name='MatrixBench',parent=[],parameters=tags),
        dict(op='matrix_test',matrix=spec),dict(op='structured',parent=['MatrixBench'],
          unit=dict(name='RampTest',variables=pins,blocks=[],definitions=[],body='\n'.join(code),feeds=[]))])

def test(revision,anchor,form):
    check(os.environ.get('MS4D_TRUSTED_TEST_HOST')=='1','Runtime disabled')
    native_report=native('read',revision,anchor,form)
    spec=editor_spec(form)
    req=fixture(spec)
    with store.editor_lock():
        check(n.head()['revision']==revision,'stale revision')
        src,base=store.checked('baseline')
        with store.stage_from(src,base['sha256']) as stage:
            initial=store.invoke(stage.name,'apply',req)
            saved=store.invoke(stage.name,'verify',req)
            check(not saved['changed'] and initial['results'][2]==saved['results'][2],'matrix fixture readback')
            folder=n.st.build(store,stage)
            outputs=[[x['id'],x['name'],x['type']] for x in saved['results'][1]['parameters']]
            compiled=[]
            for key,item in saved['results'][2].items():
                file=store.local(folder/'cfg/templates'/(str(item['report'])+'.json'))
                tree=json.loads(file.read_bytes())
                ds=tree['Dictionary']['DataSources']['0']
                columns={x['Name']:x['Scada'] for x in ds['Columns'].values() if x['Name'].startswith('Point')}
                check(ds['Ident']=='ScadaArchiveSource' and len(columns)==len(outputs)-1,'archive dictionary')
                for i,(pid,name,typ) in enumerate(outputs[1:]):
                    check(columns[name]['Ref']==str(pid) and 'Readings.'+name in str(tree['Pages']),'compiled link')
                    if key=='control':check(columns[name].get('ProcessingParameter')==3600,'flow time divisor')
                compiled.append(dict(kind=key,template=store.sha(file),references=len(columns)))
            def judge(rows):
                checks=0
                for row in rows:
                    if not all(isinstance(row.get(tag),(float,int)) for _,tag,_ in outputs):continue
                    if all(row[tag]==row['ScanNo']*(i+1) for i,(_,tag,_) in enumerate(outputs[1:])):checks+=1
                check(checks>=30,'insufficient complete vectors')
                return dict(complete_vectors=checks)
            runtime=n.demo_bench.run(store,folder,outputs,{'finish':[0,148]}, {},judge=judge)
            archive=store.local(folder/'bench'/'data.db')
            check(archive.stat().st_size<8388608,'unexpected archive size')
            def inspect(db):
                proof=[]
                for j,(pid,name,_) in enumerate(outputs[1:],1):
                    key=db.execute('select id from items where itemid=?',(pid,)).fetchone()
                    check(key,'archived parameter missing')
                    data=db.execute('select source_time,value from data_raw where archive_itemid=? and layer=0 and status_code=0 order by source_time',key).fetchall()
                    check(40<=len(data)<=1000 and all(x==j*i for i,(_,x) in enumerate(data,1)),'test ramp mismatch')
                    t0,t1=data[0][0],data[-1][0]
                    values={}
                    for method in ('step','linear'):
                        metric=Measure(label='Q',unit='m³',op='flow',method=method,per='hour',max_gap_seconds=5)
                        actual=integrate(data,t0,t1,t1-t0,metric,[])[0]
                        expected=fsum((data[i+1][0]-data[i][0])*(i+1+(0.5 if method=='linear' else 0)) for i in range(len(data)-1))*j/(3600*T)
                        check(actual['coverage']==1 and abs(actual['value']-expected)<1e-9,'archive integral mismatch')
                        values[method]=actual['value']
                    proof.append(dict(id=key[0],parameter=pid,points=len(data),first=p.stamp(t0,p.timezone.utc),
                                     last=p.stamp(t1,p.timezone.utc),**values))
                return dict(series=proof)
            summary=p.archive_read(archive,inspect)
            check(summary['project_guid']==store.DEMO_GUID,'wrong project')
            key=p.write_artifact('archives','db',archive.read_bytes())['sha256']
            return dict(revision=revision,passed=True,archive=key,source_report=native_report['report'],compiled=compiled,
                        runtime=runtime,series=summary['series'],plc_connections=0,source_project_executed=False,
                        scope='Reconstructed matrix on synthetic Examples ramps; SQLite checked after stop. No client rendering.')


def print_request(result,format,*,live=False):
    def date(s):return datetime.fromisoformat(s).strftime('%d.%m.%Y %H:%M')
    def coverage(rows):
        v=[c['total']['coverage'] for r in rows for c in r['channels'] if 'coverage' in c['total']]
        if not v:return '—'
        rate=min(v)
        if rate and rate<0.0001:return '<0,01 %'
        if .9999<rate<1:return '>99,99 %'
        return f'{100*rate:.2f} %'.replace('.',',')
    def row(kind,label,values,rows):
        return dict(kind=kind,caption=label,values=values,coverage=coverage(rows))
    lines=[]
    for g in result['groups']:
        members=[r for r in result['rows'] if r['group'].casefold()==g['name'].casefold()]
        lines.append(row('group',g['name'],g['values'],members))
        for r in members:lines.append(row('machine',r['name'],r['values'],[r]))
    lines.append(row('total','Итого',result['total']['values'],result['rows']))
    notes=[]
    headers=[]
    for m in result['measures']:
        title=m['label']+' ('+m['unit']+')'
        headers.append(title)
        if m['op']=='flow':
            method='трапеции' if m['method']=='linear' else 'левые прямоугольники'
            rate={'second':'с','minute':'мин','hour':'ч'}[m['per']]
            detail=f"интеграл {m['unit']}/{rate}, {method}, разрыв до {m['max_gap_seconds']} с"
        else:detail={'sum':'сумма принятых значений','counter':'последнее минус первое, при снижении пропуск',
                     'mean':'среднее по отсчётам, по группе среднее оборудования'}[m['op']]
        notes.append(m['label']+' — '+detail)
    notes.append('Покрытие показывает минимальную долю времени с данными по расходу. Прочерк означает отсутствие расчёта.')
    partial=result['total']['partial']
    warning='Данные неполные. Итоги относятся только к подтверждённым отсчётам и интервалам.' if partial else 'Все интервалы содержат данные.'
    if live:
        source='Изолированный Runtime    /    Предпросмотр по архивным отсчётам    /    Начало интервалов в UTC'
        def precise(s):return datetime.fromisoformat(s).strftime('%d.%m.%Y %H:%M:%S.%f')[:-3]
        period=precise(result['start'])+'    —    '+precise(result['end_exclusive'])+'     UTC    /    Конец исключён'
        notes.append('Проверены только полученные записи. Сведения о пропусках регистрации архива недоступны.')
    else:
        source=('Учебный архив' if result['project_guid'].lower()==store.DEMO_GUID else 'Автономный архив')
        source+=f"    /    SHA-256 {result['archive_sha256'][:12]}    /    Отчёт {result['report_id'][:12]}"
        period=date(result['start'])+'    —    '+date(result['end_exclusive'])+'     UTC'+result['start'][-6:]+'     Конец периода исключён'
    pivots=[]
    groups=result['groups']
    for j,m in enumerate(result['measures']):
        for start in range(0,len(groups),4):
            part=groups[start:start+4]
            # The final column always covers all groups, even on a split table.
            rows=[g for g in part]+[result['total']]
            pivots.append(dict(caption=headers[j]+'   /   '+('По группам' if len(groups)<=4 else f'Группы {start+1}–{start+len(part)}. Итог по всем группам'),
                groups=[g['name'] for g in part],labels=result['labels'],average=m['op']=='mean',
                buckets=[[g['buckets'][i][j] for g in rows] for i in range(len(result['labels']))],
                totals=[g['values'][j] for g in rows]))
    return dict(title=result['title'],period=period,source=source,headers=headers,rows=lines,warning=warning,notes=notes,format=format,pivots=pivots)

def render(result,format):
    """Called under the editor lock. Only return artifacts after complete generation."""
    check(any(x is not None for r in result['rows'] for x in r['values']),'no usable data for this period')
    if __package__:from . import matrix_files
    else:import matrix_files
    data=matrix_files.create(print_request(result,format))
    outputs={}
    for k in (['xlsx','pdf'] if format=='both' else [format]):
        raw=data[k]
        check(raw.startswith(b'%PDF-' if k=='pdf' else b'PK\x03\x04'),'invalid report')
        outputs[k]=p.write_artifact('proofs',k,raw)
    return dict(files=outputs,report_id=result['report_id'],archive_sha256=result['archive_sha256'],
                values=result['total']['values'],partial=result['total']['partial'],
                start=result['start'],end_exclusive=result['end_exclusive'])

def export(key,form,report_id,format):
    with store.editor_lock():
        result=pivot(key,form)
        check(result['report_id']==report_id,'matrix or archive changed')
        return render(result,format)
