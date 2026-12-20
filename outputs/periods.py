"""Pinned native report recipes, read-only offline history and isolated Runtime proof."""
from datetime import datetime, date, timedelta, timezone
from contextlib import closing
from hashlib import sha256
from math import isfinite, fsum
from typing import Literal
import json,os,sqlite3,re,base64
from pydantic import BaseModel,ConfigDict,Field,StrictInt
from mcp.server.mcpserver.exceptions import ToolError
if __package__:from . import native_program as n,demo_reports as reports
else:import native_program as n,demo_reports as reports
store=n.store
check=reports.check

class Strict(BaseModel):
    model_config=ConfigDict(strict=True,extra='forbid')

class ProcessingRule(Strict):
    column:StrictInt=Field(gt=0,lt=2**63)
    signal:StrictInt=Field(gt=0,lt=2**63)
    op:Literal['flow','mean','sum','counter']
    method:Literal['linear','step']|None=None
    per:Literal['hour','minute','second']|None=None
    interval_unit:Literal['Hour','Day','Minute','Second','Month']|None=None
    bad_as_null:bool|None=None

def expected_settings(rule):
    flow=rule.op=='flow'
    check((rule.per is not None)==flow and (rule.method is not None)==flow,
          'only flow requires both method and per')
    fields=dict(mode='Periodic',aggregate=dict(flow='Integral',mean='Average',counter='Delta',sum='Sum')[rule.op])
    if rule.interval_unit is not None:fields['interval_unit']=rule.interval_unit
    if rule.bad_as_null is not None:fields['bad_as_null']=rule.bad_as_null
    if flow:
        fields.update(integration_method='Trapezium' if rule.method=='linear' else 'LeftRectangle',
                      divisor=dict(hour=3600,minute=60,second=1)[rule.per])
    return fields

def processing_check(revision,report,expected):
    check(1<=len(expected)<=64 and len({r.column for r in expected})==len(expected),'select 1..64 distinct columns')
    rules=[expected_settings(r) for r in expected]
    src=native('sources',revision,report=report)
    check(src.get('report')==report and src.get('revision')==revision and 'truncated' in src,
          'rebuild the editor adapter for report settings')
    checks=[]
    for rule,fields in zip(expected,rules,strict=True):
        matches=[r for r in src['signals'] if r['column']==rule.column]
        issues=[]
        changes=[]
        if not matches:issues.append('outside_selection_or_missing' if src['truncated'] else 'missing_column')
        elif len(matches)>1:issues.append('ambiguous_column')
        else:
            row=matches[0]
            if row.get('id')!=rule.signal:issues.append('signal_mismatch')
            if row.get('type') not in ('INT','DINT','DWORD','LINT','REAL','LREAL'):issues.append('unsupported_type')
            settings=row.get('settings') or {}
            for name,value in fields.items():
                actual=settings.get(name)
                if actual!=value or isinstance(value,bool)!=isinstance(actual,bool):
                    issues.append('unknown_'+name if actual is None else 'wrong_'+name)
                    changes.append(dict(field=name,actual=actual,expected=value))
        checks.append(dict(column=rule.column,passed=not issues,issues=issues,differences=changes))
    return dict(revision=revision,report=report,passed=all(r['passed'] for r in checks),checks=checks,
                truncated=src['truncated'],scope='Selected numeric archive columns and periodic defaults only. Interval expressions, actual runtime overrides and report formulas are not evaluated.')

class Period(Strict):
    kind:Literal['shift','day','month']
    date:str=Field(pattern=r'^\d{4}-\d{2}-\d{2}$',description='Local calendar date, first day for month')
    offset_minutes:StrictInt=Field(ge=-720,le=840,description='Fixed offset from UTC in minutes, e.g. 600')
    start:str|None=Field(default=None,pattern=r'^(?:[01]\d|2[0-3]):[0-5]\d$')
    hours:StrictInt|None=Field(default=None,ge=1,le=24)

class Layout(Strict):
    name:str
    title:str=Field(min_length=1,max_length=43)
    unit:str=Field(default='',max_length=10)
    metric:Literal['sum','mean','counter']
    period:Period

class Batch(Strict):
    report:StrictInt=Field(gt=0)
    column:StrictInt=Field(gt=0)
    forms:list[Layout]=Field(min_length=1,max_length=3)

def bounds(p):
    try:d=date.fromisoformat(p.date)
    except ValueError as e:raise ToolError('Invalid calendar date') from e
    check(1970<=d.year<=2099,'date outside 1970..2099')
    check((p.kind=='shift' and p.hours and p.start) or
          (p.kind!='shift' and p.start is None and p.hours is None),'only shifts require start and hours')
    start=datetime.fromisoformat(p.date+'T'+(p.start or '00:00')).replace(tzinfo=timezone(timedelta(minutes=p.offset_minutes)))
    if p.kind=='month':
        check(d.day==1,'use first day of month')
        end=(start+timedelta(days=32)).replace(day=1)
    else:end=start+timedelta(hours=p.hours or 24)
    return start,end

def layout(form):
    reports.path([form.name])
    for s in (form.title,form.unit):
        check(s==s.strip() and all(c.isprintable() and c not in '{}<>\\' for c in s) and not s.startswith(('=','+','-','@')),'plain captions required')
    a,b=bounds(form.period)
    return dict(name=form.name,title=form.title,unit=form.unit,metric=form.metric,kind=form.period.kind,
                start=a.replace(tzinfo=None).isoformat(),end=b.replace(tzinfo=None).isoformat())

def forms_for(batch):
    forms=[layout(f) for f in batch.forms]
    check(len({f['name'].casefold() for f in forms})==len(forms),'duplicate name')
    check(all(f.period.offset_minutes==int(datetime.now().astimezone().utcoffset().total_seconds()/60)
              for f in batch.forms),'editor uses the local fixed UTC offset')
    return forms

def native(mode,revision,report=None,batch=None,plan_id=None):
    if batch:
        query=dict(report=batch.report,column=batch.column,forms=forms_for(batch))
    else:
        check(report and report>0,'positive report ID')
        query=dict(report=report)
    with store.editor_lock():
        h=n.head()
        check(h['revision']==revision,'stale native revision')
        token=sha256(json.dumps([store.VERSION,revision,h['files'],query],sort_keys=True).encode()).hexdigest()
        if mode=='apply':check(token==plan_id,'stale native plan')
        with n.scratch(n.directory(revision),h['files']) as job:
            def run(verify):
                return store.invoke(job,'native',dict(job=job,period=dict(query,verify=verify)))
            if mode=='sources':return dict(revision=revision,**run(True))
            result=run(mode=='read')
            saved=False
            if result['added']:
                check(mode in ('plan','apply'),'unexpected edit')
                check(run(True)==dict(result,added=[]),'editor reopen mismatch')
                if mode=='apply':
                    n.publish(job,h['rows'],revision)
                    saved=True
            return dict(result,revision=job if saved else revision,plan_id=token,verified=True,saved=saved)

def catalog(revision,read_db,offset,limit):
    check(0<=offset<=100000 and 1<=limit<=100,'pagination')
    with store.editor_lock():
        h=n.head()
        check(h['revision']==revision,'stale native revision')
        with n.scratch(n.directory(revision),h['files']) as job:
            db=next(n.directory(job).glob('*.fdb'))
            with read_db(db) as q:
                data=q("""select first ? skip ? i.itemid,substring(p."VALUE" from 1 for 128)
                 from items i join types t on t.typeid=i.typeid
                 left join propsstr p on p.itemid=i.itemid and p.typeid=(select typeid from types where name='DisplayName')
                 where t.name='MasterSCADA.Report' order by i.itemid""",limit+1,offset)
                return dict(revision=revision,items=[dict(id=i,name=name) for i,name in data[:limit]],more=len(data)>limit)


EPOCH=datetime(1601,1,1,tzinfo=timezone.utc)
TICKS=10_000_000
def ticks(dt):
    delta=dt-EPOCH
    return (delta.days*86400+delta.seconds)*TICKS+delta.microseconds*10

def stamp(value,tz):
    try:
        dt=(EPOCH+timedelta(microseconds=value//10)).astimezone(tz)
        return dt.isoformat(timespec='microseconds')
    except (OverflowError,TypeError,ValueError) as e:raise ToolError('Unexpected archive time') from e

def archive_file(key):
    check(bool(re.fullmatch('[A-Za-z0-9_][A-Za-z0-9_-]{0,63}',key)),'use a local archive key')
    directory=store.local(store.lab/'archives',directory=True)
    path=store.local(directory/(key+'.db'))
    check(path.stat().st_size<=4*1024**3,'use a snapshot up to 4 GiB')
    check(not any(os.path.lexists(str(path)+suffix) for suffix in ('-wal','-shm','-journal')),'use a closed standalone SQLite copy')
    return path

def archive_read(path,reader,*,events=False):
    # Trusted closed copies only. No user SQL, attach, extensions or filesystem output.
    digest=store.sha(path)
    try:
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
            db.execute('pragma query_only=ON')
            db.execute('pragma trusted_schema=OFF')
            db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH,1048576)
            import time
            until=time.monotonic()+30
            db.set_progress_handler(lambda:int(time.monotonic()>until),10000)
            tables={r[1] for r in db.execute('pragma table_list') if r[0]=='main' and r[2]=='table'}
            if events:
                check({'events_sys_props','events_recs','events_alarms','skipped_events_intervals'}<=tables,'unsupported event archive')
                props=dict(db.execute("select name,value from events_sys_props where name in ('EventsSchemeVersion','ProjectID2')"))
                check(props.get('EventsSchemeVersion')=='14' and props.get('ProjectID2'),'expected event schema 14')
            else:
                check({'sys_props','data_raw','items','skipped_data_regions'}<=tables,'unsupported archive')
                props=dict(db.execute("select name,value from sys_props where name in ('SchemeVersion','ProjectID2')"))
                check(props.get('SchemeVersion')=='6' and props.get('ProjectID2'),'expected MasterSCADA SQLite schema 6')
            result=reader(db)
            check(store.sha(path)==digest,'archive changed')
            return dict(result,archive_sha256=digest,project_guid=props['ProjectID2'])
    except sqlite3.Error as e:raise ToolError('Cannot read SQLite archive or query budget exceeded') from e

def unambiguous_id(db,key):
    check(type(key) is int and key>0,'invalid archive key')
    return len(db.execute('select 1 from items where id=? limit 2',(key,)).fetchall())==1

def items(key,offset,limit):
    check(0<=offset<=100000 and 1<=limit<=100,'invalid pagination')
    def read(db):
        has_path=any(c[1].lower()=='path' for c in db.execute('pragma table_info(items)'))
        field="case when length(path)<=180 then path end" if has_path else "null"
        rows=db.execute('select id,itemid,substr(name,1,180),first_time,last_time,'+field+
                        ' from items order by id limit ? offset ?',(limit+1,offset)).fetchall()
        def utc(x):return stamp(x,timezone.utc) if x else None
        return dict(items=[dict(archive_id=i,parameter=p,name=name,first=utc(first),last=utc(last),field_path=path) for i,p,name,first,last,path in rows[:limit]],more=len(rows)>limit)
    return archive_read(archive_file(key),read)

def find_items(key,text,owners,field_path,kind,limit,cursor,digest):
    import unicodedata
    owners=sorted(owners or [])
    check(1<=limit<=100 and len(owners)<=32 and len(set(owners))==len(owners)
          and all(0<i<2**63 for i in owners),'select 1..100 rows and up to 32 distinct owner IDs')
    check(len(text)<=96 and text==text.strip() and text.isprintable(),'expected plain catalog search')
    if field_path is not None:
        check(kind!='direct' and 1<=len(field_path)<=180 and field_path.isprintable(),'expected an exact field path')
    def fold(s):return unicodedata.normalize('NFC',s).casefold()
    pattern=fold(text)
    query=[key,text,owners,field_path,kind,limit]
    offset=0
    def marker(pos,sha):
        body=json.dumps([query,sha,pos],ensure_ascii=True).encode()
        return str(pos)+'-'+sha256(body).hexdigest()
    if cursor is not None:
        check(digest and re.fullmatch(r'[1-9][0-9]{0,5}-[a-f0-9]{64}',cursor),'repeat the archive hash and search cursor')
        offset=int(cursor.split('-')[0])
        check(offset<=100000 and cursor==marker(offset,digest),'search cursor does not match query')
    def read(db):
        from collections import Counter
        has_path=any(c[1].lower()=='path' for c in db.execute('pragma table_info(items)'))
        check(has_path or (kind=='all' and field_path is None),'archive lacks field paths')
        column='path' if has_path else 'null'
        # Only fixed schema names enter the SQL. Match literal Unicode substrings in Python.
        sql='select id,itemid,name,first_time,last_time,'+column+' from items'
        args=[]
        if owners:
            sql+=' where itemid in ('+','.join('?' for _ in owners)+')'
            args.extend(owners)
        count=seen=chars=0
        identifiers=set()
        groups=set()
        pairs=Counter()
        rows=[]
        for i,owner,name,first,last,path in db.execute(sql+' order by id limit 100001',args):
            seen+=1
            check(seen<=100000,'narrow the catalog by owner IDs')
            check(type(i) is int and i>0 and i not in identifiers and type(owner) is int and owner>0,'ambiguous or invalid catalog IDs')
            identifiers.add(i)
            check(all(x is None or type(x) is str for x in (name,path)),'invalid catalog text')
            chars+=len(name or '')+len(path or '')
            check(chars<=16000000,'narrow the catalog by owner IDs')
            address=(owner,path or '')
            pairs[address]+=1
            if kind=='field' and not path or kind=='direct' and path:continue
            if field_path is not None and field_path!=path:continue
            if pattern and pattern not in fold(name or '') and pattern not in fold(path or ''):continue
            groups.add(owner)
            if offset<=count<offset+limit:
                def when(t):
                    if t in (0,None):return None
                    check(type(t) is int,'invalid catalog timestamp')
                    return stamp(t,timezone.utc)
                rows.append((address,dict(archive_id=i,parameter=owner,name=(name or '')[:180],
                     field_path=(path or '')[:180] if has_path else None,name_truncated=len(name or '')>180,
                     path_truncated=len(path or '')>180,first=when(first),last=when(last))))
            count+=1
        return dict(items=[dict(row,address_matches=pairs[address] if has_path else None) for address,row in rows],
                    matched=count,matched_owners=len(groups),paths_available=has_path,offset=offset,
                    scope='Catalog metadata only. A field path does not prove ownership by a particular library. Duplicate addresses need review.')
    data=archive_read(archive_file(key),read)
    sha=data['archive_sha256']
    check(digest is None or digest==sha,'archive changed')
    check(not offset or offset<data['matched'],'invalid search offset')
    data['next_cursor']=marker(offset+limit,sha) if offset+limit<data['matched'] else None
    return data

def summary(rows,gaps=0):
    vals=[x for t,x in rows if x is not None]
    bad=len(rows)-len(vals)
    resets=sum(v<u for u,v in zip(vals,vals[1:]))
    return dict(samples=len(rows),valid=len(vals),rejected=bad,gaps=gaps,
        minimum=min(vals,default=None),maximum=max(vals,default=None),
        mean=fsum(vals)/len(vals) if vals else None,sum=fsum(vals) if vals else None,
        first=vals[0] if vals else None,last=vals[-1] if vals else None,
        counter=vals[-1]-vals[0] if len(vals)>=2 and not (resets or bad or gaps) else None,
        decreases=resets)

def aggregate(db,archive_id,form,offset=0,limit=0):
    spec=layout(form)
    check(0<=offset<=250000 and 0<=limit<=500 and archive_id>0,'invalid archive ID or pagination')
    info=db.execute('select itemid,substr(name,1,180),type from items where id=?',(archive_id,)).fetchone()
    check(info is not None,'unknown archive ID')
    a,b=bounds(form.period)
    start,end=ticks(a),ticks(b)
    bucket=(86400 if spec['kind']=='month' else 3600)*TICKS
    series=[[] for _ in range((end-start)//bucket)]
    points=[]
    for t,v,status in db.execute('''select source_time,value,status_code from data_raw
        where archive_itemid=? and layer=0 and source_time>=? and source_time<?
        order by source_time limit 250001''',(archive_id,start,end)):
        check(len(points)<250000,'narrow the period or prepare a smaller snapshot')
        check(type(t) is int and (not points or t>points[-1][0]),'ambiguous or invalid timestamp')
        good=status==0 and type(v) in (int,float) and isfinite(v) and abs(v)<=1e15
        point=t,v if good else None
        points.append(point)
        series[(t-start)//bucket].append(point)
    gaps=db.execute('''select t_start,t_end from skipped_data_regions where archive_itemid=? and layer=0 and t_start<? and t_end>=? limit 1001''',
                    (archive_id,end,start)).fetchall()
    check(len(gaps)<=1000,'too many archive gaps')
    rows=[]
    for i,group in enumerate(series):
        left=start+i*bucket
        count=sum(u<left+bucket and v>=left for u,v in gaps)
        time=(a+timedelta(seconds=i*bucket//TICKS)).strftime('%d.%m' if spec['kind']=='month' else '%H:%M')
        rows.append(dict(time=time,**summary(group,count)))
    total=summary(points,len(gaps))
    notices=[]
    if not total['valid']:notices.append('no_valid_values')
    if total['rejected']:notices.append('bad_quality_or_non_numeric')
    if total['gaps']:notices.append('skipped_regions')
    if any(not r['valid'] for r in rows):notices.append('empty_buckets')
    if form.metric=='counter' and total['decreases']:notices.append('counter_decrease')
    if form.metric=='counter' and total['counter'] is None:notices.append('counter_unavailable')
    # Equal-width time bins across the observed trace. Never join missing bins.
    size=180
    bins=[[] for _ in range(size)]
    if points:
        span=max(1,points[-1][0]-points[0][0])
        for t,x in points:bins[(size-1)*(t-points[0][0])//span].append(x)
    trend=[fsum(g)/len(g) if g and None not in g else None for g in bins]
    return dict(spec=spec,trend=trend,archive_id=archive_id,parameter=info[0],signal=info[1],
        start=a.isoformat(),end_exclusive=b.isoformat(),layer=0,total=total,
        result=total[form.metric],warnings=notices,buckets=rows,
        first_sample=stamp(points[0][0],a.tzinfo) if points else None,
        last_sample=stamp(points[-1][0],a.tzinfo) if points else None,
        records=[dict(time=stamp(t,a.tzinfo),ticks=t,value=x) for t,x in points[offset:offset+limit]],
        more=offset+limit<len(points))

def query(key,archive_id,form,offset=0,limit=0):
    return archive_read(archive_file(key),lambda db:aggregate(db,archive_id,form,offset,limit))


def write_artifact(directory,key,data):
    folder=store.lab/directory
    folder.mkdir(exist_ok=True)
    store.local(folder,directory=True)
    digest=sha256(data).hexdigest()
    dest=folder/(digest+'.'+key)
    if not dest.exists():
        with dest.open('xb') as out:out.write(data)
    check(store.sha(dest)==digest,'artifact hash mismatch')
    return dict(file=str(dest),sha256=digest,bytes=len(data))

def export(key,archive_id,form,expected_sha256,format):
    r=query(key,archive_id,form)
    check(r['archive_sha256']==expected_sha256,'archive changed; repeat archive_period')
    check(r['total']['valid']>0,'no valid observations')
    total=r['total']
    warning=[]
    if total['gaps']:warning.append('Разрывы архива')
    if total['rejected']:warning.append('Есть отбракованные точки')
    if 'empty_buckets' in r['warnings']:warning.append('Есть пустые интервалы')
    if r['result'] is None:warning.append('Итог недоступен')
    if 'counter_decrease' in r['warnings']:warning.append('Снижение счётчика')
    def dt(k):return datetime.fromisoformat(r[k]).strftime('%d.%m %H:%M:%S')
    demo=r['project_guid'].lower()==store.DEMO_GUID
    args=dict(spec=r['spec'],zone='UTC'+r['start'][-6:],
        origin=('Учебный архив' if demo else 'Автономный архив')+f"    /    Параметр {r['parameter']}    /    SHA-256 {expected_sha256[:12]}",
        warning='   /   '.join(warning) or 'Все полученные отсчёты имеют код качества 0.',
        note='Средние по интервалам      '+dt('first_sample')+'   —   '+dt('last_sample'),
        buckets=r['buckets'],total=total,trend=r['trend'],format=format)
    with store.editor_lock():
        results=store.invoke('0'*32,'period_export',args)
        files={}
        for k in (['pdf','xlsx'] if format=='both' else [format]):
            data=base64.b64decode(results[k],validate=True)
            check(data.startswith(b'%PDF-' if k=='pdf' else b'PK\x03\x04'),'invalid export')
            files[k]=write_artifact('proofs',k,data)
        return dict(files=files,archive_sha256=expected_sha256,total=total,warnings=r['warnings'])

def fixture(forms):
    tags=[dict(name='ScanNo',type='INT',value='0'),dict(name='Reading',type='REAL',value='0')]
    pins=[dict(name=t['name'],direction='output',type=t['type'],initial=t['value']) for t in tags]
    body='ScanNo := ScanNo + 1;\nReading := Reading + 0.5;'
    return dict(steps=[dict(op='isolate_example'),dict(op='object',name='ReportBench',parent=[],parameters=tags),
         dict(op='archive_test',periods=forms),dict(op='structured',parent=['ReportBench'],unit=dict(name='HistorySource',variables=pins,blocks=[],definitions=[],body=body,feeds=[]))])

def test(revision,batch):
    check(os.environ.get('MS4D_TRUSTED_TEST_HOST')=='1','Runtime disabled')
    evidence=native('read',revision,batch=batch)
    return run_fixture(revision,evidence,forms_for(batch))

def run_fixture(revision,evidence,forms,filters=None):
    check(os.environ.get('MS4D_TRUSTED_TEST_HOST')=='1','Runtime disabled')
    req=fixture(forms)
    if filters:
        req['steps'].append(dict(op='filter_test',name=forms[0]['name'],reportFilters=filters))
    with store.editor_lock():
        check(n.head()['revision']==revision,'stale revision')
        src,base=store.checked('baseline')
        with store.stage_from(src,base['sha256']) as stage:
            created=store.invoke(stage.name,'apply',req)
            saved=store.invoke(stage.name,'verify',req)
            check(not saved['changed'] and created['results'][2]['reports']==saved['results'][2]['reports'],'template readback')
            if filters:check(saved['results'][-1]==created['results'][-1],'filter readback')
            folder=n.st.build(store,stage)
            outputs=[[p['id'],p['name'],p['type']] for p in saved['results'][1]['parameters']]
            parameter=outputs[1][0]
            verified=[]
            for report in saved['results'][2]['reports']:
                path=store.local(folder/'cfg/templates'/(str(report['id'])+'.json'))
                tree=json.loads(path.read_bytes())
                source=tree['Dictionary']['DataSources']['0']
                cols=source['Columns'].values()
                check(source['Ident']=='ScadaArchiveSource' and
                      any(c['Name']=='Reading' and c['Scada']['Ref']==str(parameter) for c in cols),'compiled archive link')
                check('StiChart' in str(tree['Pages']) and 'History.Reading' in str(tree['Pages']),'compiled chart')
                def expressions(node):
                    if isinstance(node,dict):
                        for k,v in node.items():
                            if k=='Expression' and isinstance(v,str):yield v
                            else:yield from expressions(v)
                    if isinstance(node,list):
                        for value in node:yield from expressions(value)
                expressions_found=set(expressions(tree))
                for key in ('start','end'):
                    dt=datetime.fromisoformat(report['spec'][key])
                    expr=f'new DateTime({dt.year}, {dt.month}, {dt.day}, {dt.hour}, {dt.minute}, {dt.second})'
                    check(expr in expressions_found,'compiled calendar boundary')
                if filters:
                    band=next(c for c in tree['Pages']['0']['Components'].values() if c.get('Name')=='Samples')
                    rules=list(band.get('Filters',{}).values())
                    check(band.get('DataSourceName')=='History' and band.get('FilterOn',True) and len(rules)==1 and
                          rules[0]['Item']=='Expression' and rules[0]['Expression']['Value']==saved['results'][-1]['predicate'],
                          'compiled filter mismatch')
                    variables={v['Name']:v for v in tree['Dictionary'].get('Variables',{}).values()}
                    for f in filters:
                        if f['parameter']:
                            v=variables.get(f['parameter'],{})
                            check(v.get('RequestFromUser') and v.get('Type')=='System.Double' and
                                  float(v.get('Value','nan'))==f['value'],'compiled parameter mismatch')
                verified.append(dict(name=report['spec']['name'],sha256=store.sha(path)))
            def judge(trace):
                values=[r for r in trace if type(r.get('ScanNo')) is int and type(r.get('Reading')) in (int,float)]
                check(len(values)>=60,'short runtime trace')
                return dict(samples=len(values),last=values[-1]['ScanNo'])
            rt=n.demo_bench.run(store,folder,outputs,{'finish':[0,161]}, {},judge=judge)
            archive=store.local(folder/'bench'/'data.db')
            check(archive.stat().st_size<8388608,'unexpected test archive')
            def read(db):
                item=db.execute("select id from items where itemid=? and name like '%.ReportBench.Reading'",(parameter,)).fetchone()
                check(item is not None,'test archive entry')
                raw=db.execute("select value from data_raw where archive_itemid=? and layer=0 and status_code=0 order by source_time limit 1001",item).fetchall()
                count=len(raw)
                check(40<=count<=1000 and all(x==(i+1)/2 for i,(x,) in enumerate(raw)),'incomplete or inconsistent runtime series')
                formulas=store.invoke('0'*32,'period_sums',[x for x, in raw])
                check([i['metric'] for i in formulas]==['sum','mean','counter'] and
                      all(i['points']==count for i in formulas),'Stimulsoft totals')
                return dict(formulas=formulas,archive_id=item[0],count=count,sum=fsum(x for x, in raw),mean=(count+1)/4,expected=count*(count+1)/4)
            info=archive_read(archive,read)
            check(info['project_guid']==store.DEMO_GUID and info['sum']==info['expected'],'runtime total mismatch')
            saved_db=write_artifact('archives','db',archive.read_bytes())
            return dict(passed=True,revision=revision,source_project_executed=False,scope='Examples with reconstructed native layouts and synthetic ST',
                templates=verified,source=evidence['source'],archive=saved_db['sha256'],history=info,
                runtime=rt,plc_connections=0,report_rendered_by_runtime=False)
