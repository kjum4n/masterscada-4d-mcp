"""Read-only JSON diagnostics for one explicitly pinned local imitation Runtime."""
from datetime import datetime,timezone
from contextlib import contextmanager
from http.client import HTTPConnection,HTTPException
from threading import Lock
from math import isfinite
from pydantic import StrictInt,StrictFloat,StrictBool,BaseModel,ConfigDict,Field
from time import monotonic,sleep
import json,os,re,secrets
from mcp.server.mcpserver.exceptions import ToolError
if __package__:from . import demo_store as store
else:import demo_store as store

URL='http://127.0.0.1:8045'
TYPES={'INT','DINT','REAL','LREAL','BOOL'}
METHODS=frozenset('GetState|Login|Logout|CreateDataSubscription|DeleteDataSubscription|CreateMonitoredDataItems|PublishData|HistoryReadRaw|CreateEventSubscription|DeleteEventSubscription|CreateMonitoredEvents|PublishEvents|GetArchiveItems|GetArchivedEvents|RefreshEvents|GetTaskStatistics|GetEventsArchiveState'.split('|'))
lock=Lock()

def require(ok,why):
    if not ok:raise ToolError('Runtime: '+why)

def instance_locations(tags,locations):
    require(type(locations)==dict and set(locations)<=set(tags),'unapproved instance alias')
    seen=set()
    for pair in locations.values():
        require(type(pair)==list and len(pair)==2 and type(pair[0]) is int and 0<pair[0]<2**63
                and type(pair[1]) is str and re.fullmatch(r'[A-Za-zА-Яа-яЁё_][A-Za-zА-Яа-яЁё_0-9]{0,63}',pair[1]),
                'expected instance ID and a simple archive field')
        key=(pair[0],pair[1].casefold())
        require(key not in seen,'duplicate instance archive field')
        seen.add(key)

def archive_address(p,tag):
    item,typ=p['tags'][tag]
    instance,path=p.get('instance_archives',{}).get(tag,(item,''))
    return dict(taskId=0,itemId=instance,path=path,type=typ)

def profile():
    raw=os.getenv('MS4D_DIAGNOSTIC_PROFILE','')
    require(os.getenv('MS4D_TRUSTED_TEST_HOST')=='1' and 0<len(raw)<=8192,'diagnostics disabled')
    try:
        p=json.loads(raw,object_pairs_hook=store.unique_fields,parse_constant=store.reject_constant)
        assert_keys={'url','project_id','version','tags'}
        require(type(p)==dict and assert_keys<=set(p)<=assert_keys|{'confirmations','event_archive','instance_archives'} and p['url']==URL and p['project_id']==store.DEMO_GUID,'unapproved fixture')
        require(type(p['version'])==str and re.fullmatch('[0-9]{1,12}',p['version']),'version required')
        if 'event_archive' in p:
            require(type(p['event_archive'])==int and 0<p['event_archive']<2**63,'invalid event archive')
        tags=p['tags']
        require(type(tags)==dict and 1<=len(tags)<=32,'select up to 32 local fixture tags')
        ids=set()
        for name,pair in tags.items():
            require(re.fullmatch('[A-Za-z][A-Za-z0-9_]{0,47}',name) and type(pair)==list and len(pair)==2
                and type(pair[0])==int and 0<pair[0]<2**63 and pair[0] not in ids and type(pair[1])==str
                and pair[1] in TYPES,'invalid tag allowlist')
            ids.add(pair[0])
        instance_locations(tags,p.get('instance_archives',{}))
        confirmations=p.get('confirmations',{})
        require(type(confirmations)==dict and all(t in tags and type(k)==str and k in tags and k!=t
            and tags[k][1] in ('INT','DINT') and k not in confirmations for t,k in confirmations.items()),
            'invalid confirmation counters')
        return p
    except (TypeError,KeyError,ValueError,RecursionError):raise ToolError('Invalid diagnostic profile') from None

class Fault(Exception):pass

def decode(method,raw):
    class Pairs(list):pass
    def convert(obj,root=False):
        if isinstance(obj,Pairs):
            data={}
            for k,v in obj:
                if k in data:
                    # MasterSCADA 1.3 emits a duplicate cursor and duplicate Logout code.
                    if root and method=='PublishData' and k=='sequenceNumber':
                        valid(type(data[k])==type(v)==int and 0<=data[k]<=2**32 and 0<=v<=2**32)
                    elif root and method=='Logout' and k=='code':
                        valid(type(data[k])==type(v)==int and data[k]==v==0)
                    else:raise Fault('invalid_response')
                data[k]=convert(v)
            return data
        if isinstance(obj,list):return [convert(v) for v in obj]
        return obj
    return convert(json.loads(raw,object_pairs_hook=Pairs,parse_constant=store.reject_constant),True)

_metrics_lock=Lock()
_counters={}
_health={'state':'unobserved','outages':0,'recoveries':0,'last_change_utc':None}

def metrics():
    """Process-local summaries only, without requests, tag values, aliases or session identifiers."""
    with _metrics_lock:
        methods={m:dict(n,mean_ms=round(n['total_ms']/n['calls'],2)) for m,n in _counters.items()}
        return dict(transport=dict(_health),methods=methods,scope='Current MCP process. Transport state from GetState only.')

def record(method,status,elapsed):
    with _metrics_lock:
        entry=_counters.setdefault(method,dict(calls=0,errors=0,total_ms=0,max_ms=0))
        entry['calls']+=1
        entry['errors']+=int(status!='ok')
        entry.update(last_status=status,last_ms=elapsed,total_ms=round(entry['total_ms']+elapsed,2),
                     max_ms=max(elapsed,entry['max_ms']))
        if method=='GetState':
            seen=_health['state']
            state='responding' if status=='ok' else ('disconnected' if status=='disconnected' else 'error')
            if state!=seen:
                _health['outages']+=int(state=='disconnected')
                _health['recoveries']+=int(state=='responding' and seen=='disconnected')
                _health.update(state=state,last_change_utc=datetime.now(timezone.utc).isoformat(timespec='seconds'))

def post(method,**args):
    if method not in METHODS:raise Fault('method_refused')
    start=monotonic()
    status='invalid_response'
    try:
        result=_post(method,**args)
        status='ok'
        return result
    except Fault as e:
        status=str(e)
        raise
    finally:
        record(method,status,round((monotonic()-start)*1000,2))

def _post(method,**args):
    conn=HTTPConnection('127.0.0.1',8045,timeout=2.5)
    try:
        conn.request('POST','/Methods/'+method,json.dumps(args,allow_nan=False).encode(),
                     {'Content-Type':'application/json','Connection':'close'})
        resp=conn.getresponse()
        if resp.status in (401,403):raise Fault('access_denied')
        if resp.status!=200:raise Fault('http_error')
        raw=resp.read(524289)
        if len(raw)>524288:raise Fault('response_too_large')
        data=decode(method,raw)
        if not isinstance(data,dict):raise Fault('invalid_response')
        if type(data.get('code'))!=int:raise Fault('invalid_response')
        if data['code']!=0:
            if method=='Login':raise Fault('access_denied')
            if method in ('HistoryReadRaw','GetArchiveItems','GetArchivedEvents','GetEventsArchiveState'):raise Fault(f"{method}_error_{data['code']}")
            raise Fault('api_error')
        return data
    except (OSError,HTTPException):raise Fault('disconnected') from None
    except (TypeError,ValueError,RecursionError,ToolError):raise Fault('invalid_response') from None
    finally:conn.close()

def state(p):
    r=post('GetState')
    if r.get('projectId')!=p['project_id'] or str(r.get('projectVersion'))!=p['version']:
        raise Fault('project_mismatch')
    if r.get('errorText'):raise Fault('runtime_error')
    if not r.get('projectSessionId'):raise Fault('invalid_response')
    return r['projectSessionId']

def identity(p):
    return dict(connection='connected',project_id=p['project_id'],project_version=p['version'])

def status():
    p=profile()
    try:state(p)
    except Fault as e:return dict(connection=str(e),tags=[])
    return dict(identity(p),tags=sorted(p['tags']))

def valid(ok):
    if not ok:raise Fault('invalid_response')

@contextmanager
def access(p,kind=None):
    initial=state(p)
    session=post('Login',login='',password='',locale='ru').get('sessionId')
    valid(session)
    args=dict(sessionId=session)
    try:
        if kind:
            sub=post('Create'+kind+'Subscription',**args).get('subscriptionId')
            valid(sub)
            args['subscriptionId']=sub
        try:
            yield args
            if state(p)!=initial:raise Fault('runtime_restarted')
        finally:
            if kind:post('Delete'+kind+'Subscription',**args)
    finally:post('Logout',sessionId=session,login='',password='')

def observe(p,kind,query):
    if not lock.acquire(False):return dict(connection='busy')
    try:
        with access(p,kind) as args:
            result=query(args)
        return dict(identity(p),**result)
    except Fault as e:return dict(connection=str(e))
    except (ValueError,TypeError,KeyError,IndexError,AttributeError,OverflowError,OSError):return dict(connection='invalid_response')
    finally:lock.release()

def instant(ms):
    valid(type(ms)==int and 0<ms<253402300799000)
    return datetime.fromtimestamp(ms/1000,timezone.utc).isoformat(timespec='milliseconds')

def point(rec,typ,now,stale_ms):
    t=rec.get('sourceTime')
    code=rec.get('statusCode')
    valid(code is None or type(code)==int and 0<=code<2**32)
    v=rec.get('value')
    valid(v is None or (type(v)==bool if typ=='BOOL' else type(v) in (float,int) and isfinite(v)))
    stamp=instant(t) if t is not None else None
    age=None if stamp is None else now-t
    return dict(value=v,source_utc=stamp,source_ms=t,age_ms=age,
        freshness='unknown' if age is None else 'clock_skew' if age<0 else 'stale' if age>stale_ms else 'fresh',
        quality_code=code,quality='unknown' if code is None else 'good' if code==0 else 'nonzero')

def read(tags,samples=1,stale_ms=2000):
    return _collect(tags,samples,stale_ms,0)

def watch(tags,seconds=2,stale_ms=500):
    require(1<=seconds<=5,'invalid seconds')
    return _collect(tags,12,stale_ms,seconds)

SCALE_KINDS={1:'Hi',2:'HiHi',3:'Lo',4:'LoLo',9:'ActiveHiHi',10:'ActiveHi',11:'ActiveLo',12:'ActiveLoLo'}

def published_point(rec,typ,now,stale_ms):
    row=point(rec,typ,now,stale_ms)
    omitted='statusCode' not in rec and rec.get('value') is not None
    effective=0 if omitted else row['quality_code']
    return dict(row,effective_quality_code=effective,effective_quality='good' if omitted else row['quality'],
                status_encoding='implicit_zero' if omitted else
                'explicit' if row['quality_code'] is not None else 'unknown',
                timestamp_origin='unverified' if row['source_ms'] is not None else 'absent')

def scale_read(tags,seconds):
    p=profile()
    require(1<=seconds<=5 and 1<=len(tags)<=4 and all(t in p['tags'] and p['tags'][t][1]!='BOOL' for t in tags),
            'select 1..4 allowed numeric aliases for 1..5 seconds')
    return _collect(tags,1,2000,seconds,scale=True)

def quality_review(tags,seconds,stale_ms):
    require(1<=len(tags)<=8 and 1<=seconds<=5,'select 1..8 aliases for 1..5 seconds')
    return _collect(tags,1,stale_ms,seconds,quality=True)

def quality_summary(item,total):
    pts=item['samples']
    def counts(key,options):
        return {k:sum(r[key]==k for r in pts) for k in options}
    codes=sorted({r['effective_quality_code'] for r in pts if r['effective_quality_code']})
    return dict(state=item['state'],monitored_item_status=item['monitored_item_status'],type=item['type'],
                received=total,reviewed=len(pts),truncated=total>len(pts),
                last=pts[-1] if pts else None,missing_values=sum(r['value'] is None for r in pts),
                encoding=counts('status_encoding',['explicit','implicit_zero','unknown']),
                raw=counts('quality',['good','nonzero','unknown']),
                effective=counts('effective_quality',['good','nonzero','unknown']),
                nonzero_codes=codes,transitions=sum(a['effective_quality_code']!=b['effective_quality_code']
                        for a,b in zip(pts,pts[1:])),
                timestamp_age=counts('freshness',['fresh','stale','clock_skew','unknown']))

def _collect(tags,samples,stale_ms,seconds,*,compare=False,scale=False,quality=False):
    p=profile()
    require(1<=len(tags)<=16 and len(set(tags))==len(tags) and all(t in p['tags'] for t in tags),'select unique allowed aliases')
    require(1<=samples<=12 and 1<=stale_ms<=86400000,'invalid samples or stale_ms')
    requested=tags[:]
    markers=p.get('confirmations',{}) if seconds and not compare and not scale and not quality else {}
    tags=list(dict.fromkeys(tags+[markers[k] for k in tags if k in markers]))
    def query(args):
        items=[dict(itemId=p['tags'][t][0],type=p['tags'][t][1],taskId=0,path='',clientHandle=i+1,
                    timestampsToReturn='Source',queueSize=12,dataSourceId='MPLCDataSource') for i,t in enumerate(tags)]
        if scale:
            for item in items:item.update(withScaleParams=True,withScaleActive=True)
        res=post('CreateMonitoredDataItems',**args,items=items)['items']
        valid(type(res)==list and len(res)==len(tags))
        codes={r['clientHandle']:r['statusCode'] for r in res}
        valid(set(codes)==set(range(1,len(tags)+1)) and all(type(x)==int for x in codes.values()))
        rows={i:[] for i in codes}
        received={i:0 for i in codes}
        limits={i:{} for i in codes}
        activity={i:{} for i in codes}
        cursor=0
        end=monotonic()+(seconds or 4)
        now=None
        while monotonic()<end and any(not c for c in codes.values()):
            if not seconds and all(codes[i] or rows[i] for i in codes) and max(map(len,rows.values()))>=samples:break
            packet=post('PublishData',**args,ackSequenceNumber=cursor)
            cursor=packet.get('sequenceNumber',cursor)
            now=packet['serverTime']
            instant(now)
            for r in packet.get('recs',[]):
                i=r['clientHandle']
                valid(type(i)==int and i in rows and codes[i]==0)
                kind=r.get('type',0)
                valid(type(kind)==int and (kind==0 or kind in SCALE_KINDS))
                if kind:
                    if scale:
                        limits[i][kind]=r
                        if kind>=9:
                            v=r.get('value')
                            valid(type(v)==bool or v is None)
                            status=r.get('statusCode')
                            if v is not None and (status is None or status==0):
                                key=SCALE_KINDS[kind]
                                flags=activity[i].setdefault(key,dict(observed_true=False,observed_false=False))
                                flags['observed_true' if v else 'observed_false']=True
                    continue
                received[i]+=1
                rows[i].append(r)
                rows[i]=rows[i][-(128 if seconds else samples):]
            sleep(.06)
        result={}
        for i,t in enumerate(tags,1):
            typ=p['tags'][t][1]
            points=[published_point(r,typ,now,stale_ms) for r in rows[i]]
            result[t]=dict(type=typ,monitored_item_status=codes[i],samples=points,
                state='rejected' if codes[i] else 'observed' if points else 'no_data')
        if scale:
            for i,t in enumerate(tags,1):
                entry=result[t]
                readings=entry.pop('samples')
                fields={SCALE_KINDS[k]:published_point(rec,'BOOL' if k>=9 else entry['type'],now,stale_ms)
                        for k,rec in limits[i].items()}
                entry.update(last=readings[-1] if readings else None,scale=fields,activity=activity[i],
                             unobserved=[key for key in SCALE_KINDS.values() if key not in fields])
            return dict(server_utc=instant(now) if now else None,tags=result,
                        scope='Last fields and observed flags in this subscription. Unobserved is not disabled. No acknowledgments.')
        if quality:
            return dict(server_utc=instant(now) if now else None,
                        tags={t:quality_summary(result[t],received[i]) for i,t in enumerate(tags,1)},
                        scope='Last 128 PublishData values per alias. Missing code implies zero only with a value. Age at final packet is not evidence of device connectivity.')
        if compare:
            return compare_archive(p,requested,result,dict(sessionId=args['sessionId']),now)
        if seconds:
            result={k:evidence(result[k],result.get(markers.get(k)),stale_ms) for k in requested}
        return dict(server_utc=instant(now) if now else None,tags=result)
    return observe(p,'Data',query)

def parent_path(value):
    if type(value)==str and 1<=len(value)<=512 and value.isprintable() and value==value.strip():return value
    return None

def alarms(seconds=0,min_severity=0,by_object=False,object_path=None):
    scoped=object_filter(by_object,object_path)
    require(0<=seconds<=12 and 0<=min_severity<=65535,'invalid event interval or severity')
    p=profile()
    def query(args):
        fields=[dict(name=k,type=t) for k,t in [('Active','BOOL'),('Message','STRING'),('Severity','INT'),
                    ('Time','DATE_AND_TIME'),('AlarmId','STRING'),('EventType','STRING'),('UpdateType','STRING'),('EventId','STRING'),('ActiveTime','DATE_AND_TIME'),('SourceName','STRING'),('ExternalPath','STRING'),('SourcePath','STRING'),('EventFullObjectName','STRING')]]
        res=post('CreateMonitoredEvents',**args,items=[dict(clientHandle=1,taskId=0,path='',fields=fields,filter='')])
        if res['items'][0]['statusCode']!=0:raise Fault('events_unavailable')
        post('RefreshEvents',**args)
        cursor=0
        active={}
        updates=0
        seen=[]
        peak=0
        incomplete=False
        ambiguous=unmatched=unresolved=0
        end=monotonic()+(seconds or .8)
        for _ in range(110):
            sleep(.12)
            packet=post('PublishEvents',**args,ackSequenceNumber=cursor)
            cursor=packet.get('sequenceNumber',cursor)
            for rec in packet.get('recs',[]):
                valid(rec['clientHandle']==1)
                row=rec.get('fields')
                if not row:continue
                valid(type(row)==list and len(row)==len(fields))
                enabled,msg,priority,ms,alarm,event,change,ident,activated,source,external,path,owner=row
                valid(type(enabled)==bool and type(msg)==str and type(priority)==int)
                valid(type(ident) in (str,int) and type(event) in (str,int) and type(alarm) in (str,int))
                # AlarmId may be 0 until the first event is archived. Match the activation instead.
                valid(activated is None or type(activated)==int)
                if scoped and priority<min_severity:continue
                owner=parent_path(owner)
                if owner is None:unresolved+=1
                if object_path is not None and object_path!=owner:continue
                details=dict(object_path=owner) if scoped else {}
                key=(event,msg,priority,owner,source,external,path,activated or ('id',alarm))
                if activated:instant(activated)
                if not activated:ambiguous+=1
                if enabled and key in active:ambiguous+=1
                if not enabled and key not in active:unmatched+=1
                updates+=1
                if enabled:active[key]=dict(**details,message=msg[:256],severity=priority,time_utc=instant(ms),active_since=instant(activated) if activated else None)
                else:active.pop(key,None)
                valid(len(active)<=128)
                peak=max(peak,len(active))
                if seconds and priority>=min_severity:
                    if len(seen)<256:
                        seen.append(dict(**details,active=enabled,message=msg[:256],severity=priority,time_utc=instant(ms),
                            kind=rec.get('recType'),active_since=instant(activated) if activated else None,active_count=len(active)))
                    else:incomplete=True
            if monotonic()>=end and not packet.get('hasMore'):break
        result=dict(active=[v for v in active.values() if v['severity']>=min_severity],updates=updates,unresolved_objects=unresolved,
                    count_scope='selected' if scoped else 'all_notifications',
                    scope='observed during refresh and subscription only',ambiguous=ambiguous,unmatched_clears=unmatched,
                    pending=bool(packet.get('hasMore')),server_utc=instant(packet['serverTime']))
        if seconds:result.update(events=seen,truncated=incomplete,peak_active=peak)
        return result
    return observe(p,'Event',query)

def cache_id_available(meta):
    # GetArchiveItems uses -1 for an item with no archive. Cache IDs are signed int64.
    value=meta.get('archiveItemId')
    return type(value) is int and 0<=value<2**63

def history(tag,seconds=30,limit=100,*,paged=False):
    p=profile()
    require(tag in p['tags'],'select an allowed alias')
    require(1<=seconds<=300 and 1<=limit<=500,'invalid seconds or limit')
    def query(args):
        item,typ=p['tags'][tag]
        res=post('GetArchiveItems',**args,items=[archive_address(p,tag)])
        if not res.get('items'):raise Fault('archive_unavailable')
        valid(len(res['items'])==1)
        meta=res['items'][0]
        if type(meta.get('statusCode')) is not int or meta['statusCode']!=0 or not cache_id_available(meta):raise Fault('archive_unavailable')
        valid(meta.get('type')==typ)
        end=res['serverTime']
        instant(end)
        start=max(end-seconds*1000,meta.get('startTime') or 0)
        valid(0<start<=end)
        points,more=raw_points(args,meta,typ,start,end,paged)
        if paged:return dict(tag=tag,type=typ,start_utc=instant(start),end_utc=instant(end),
                             samples=points,session=state(p))
        return dict(tag=tag,type=typ,start_utc=instant(start),end_utc=instant(end),
                    samples=points[-limit:],truncated=bool(len(points)>limit or more))
    return observe(p,None,query)

def evidence(signal,counter,stale_ms):
    """Only a distinct, later counter observation in this subscription confirms acquisition."""
    values=signal['samples']
    last=values[-1] if values else None
    out=dict(type=signal['type'],state=signal['state'],sample=last,records=len(values),
             source_freshness='unknown',reason='no_confirmation_configured',confirmation_utc=None,
             confirmation_age_ms=None,advances=0)
    if last:
        out['sample']=dict(last)
        out['sample']['timestamp_freshness']=out['sample'].pop('freshness')
    def unknown(reason):
        return dict(out,reason=reason)
    if not last or last['value'] is None:return unknown('no_value')
    if last['quality']=='nonzero':return unknown('value_quality_nonzero')
    if counter is None:return out
    if counter['state']!='observed':return unknown('counter_unavailable')
    prev=confirmed=None
    for rec in counter['samples']:
        if rec['quality']=='nonzero':return unknown('counter_quality_nonzero')
        val,t=rec['value'],rec['source_ms']
        if type(val)!=int or t is None:return unknown('missing_counter_metadata')
        if rec['age_ms']<0:return unknown('clock_skew')
        if prev:
            if t<prev[1] or val<prev[0]:return unknown('counter_reset')
            if val>prev[0]:
                if t==prev[1]:return unknown('ambiguous_time')
                confirmed=rec
                out['advances']+=1
        prev=(val,t)
    if not confirmed:return unknown('no_observed_advance')
    return dict(out,source_freshness='fresh' if confirmed['age_ms']<=stale_ms else 'stale',
                reason='source_counter',confirmation_utc=confirmed['source_utc'],confirmation_age_ms=confirmed['age_ms'])

def complete_window(fetch,start,end):
    """Split at integer millisecond boundaries. Never silently truncate a dense page."""
    todo=[(start,end)]
    rows=[]
    for _ in range(15):
        lo,hi=todo.pop()
        part,more=fetch(lo,hi)
        if more:
            if lo>=hi:raise Fault('archive_too_dense')
            mid=(lo+hi)//2
            todo.extend([(mid+1,hi),(lo,mid)])
        else:
            for row in part:
                valid(type(row)==list and len(row)==3 and type(row[0])==int and lo<=row[0]<=hi)
                rows.append(row)
                if len(rows)>4096:raise Fault('archive_too_dense')
        if not todo:return rows
    raise Fault('archive_too_dense')

_windows={}
_window_lock=Lock()

_ranges={}

def archive_range(tag,start_ms,stop_ms,slice_ms,limit,cursor=None):
    """Half-open time slices. A cursor either finishes its buffered slice or starts the next one."""
    p=profile()
    require(tag in p['tags'],'select an approved alias')
    require(0<start_ms<stop_ms<253402300799000 and stop_ms-start_ms<=31*86400000,
            'select up to 31 days with an exclusive stop_ms')
    require(1000<=slice_ms<=300000 and 1<=limit<=500,'invalid time slice or row limit')
    spec=(tag,start_ms,stop_ms,slice_ms,limit,p)
    if not lock.acquire(False):return dict(connection='busy')
    try:
        for key,entry in list(_ranges.items()):
            if entry[0]<=monotonic():del _ranges[key]
        offset=total=0
        lo=start_ms
        cached=None
        if cursor is not None:
            require(re.fullmatch('[0-9a-f]{32}',cursor) and cursor in _ranges,'unknown or expired range cursor')
            _,previous,session,lo,cached,offset,total=_ranges[cursor]
            require(previous==spec,'range settings changed')
            del _ranges[cursor]
            if state(p)!=session:raise Fault('runtime_restarted')
        else:session=state(p)
        hi=min(stop_ms,lo+slice_ms)
        if cached is None:
            with access(p) as args:
                if state(p)!=session:raise Fault('runtime_restarted')
                now,info=archive_index(p,[tag],args)
                require(stop_ms<=now,'stop_ms is in the future')
                row,meta=info[tag]
                if row['state']!='indexed':
                    return dict(identity(p),tag=tag,index_state=row['state'],complete=False,
                                samples=[],next_cursor=None,resume_ms=lo,records_read=total)
                first,last=max(lo,row['first_ms']),min(hi-1,row['last_ms'])
                points=[]
                if first<=last:points,_=raw_points(args,meta,row['type'],first,last,True)
                for point_row in points:point_row.pop('age_ms',None)
                cached=dict(samples=points,**sample_evidence(points))
        points=cached['samples']
        chunk=points[offset:offset+limit]
        index=offset+len(chunk)
        done=index==len(points)
        token=None
        if not done or hi<stop_ms:
            if len(_ranges)>=4:del _ranges[next(iter(_ranges))]
            token=secrets.token_hex(16)
            _ranges[token]=(monotonic()+120,spec,session,hi if done else lo,None if done else cached,
                            0 if done else index,total+len(chunk))
        return dict(identity(p),tag=tag,type=p['tags'][tag][1],index_state='indexed',
                    slice_start_ms=lo,slice_stop_ms=hi,slice_records=len(points),slice_offset=offset,
                    slice_sha256=cached['samples_sha256'],slice_complete=done,
                    samples=chunk,records_read=total+len(chunk),next_cursor=token,complete=token is None,
                    scope='Exclusive stop. Independent slice snapshots in one Runtime session. Completion does not imply continuous coverage.')
    except Fault as e:
        _ranges.clear()
        return dict(connection=str(e))
    except (ValueError,TypeError,KeyError,IndexError,AttributeError,OverflowError,OSError):
        return dict(connection='invalid_response')
    finally:lock.release()

def history_page(tag,seconds=30,limit=100,cursor=None):
    p=profile()
    require(tag in p['tags'] and 1<=seconds<=300 and 1<=limit<=500,'invalid page parameters')
    spec=(tag,seconds,limit,p)
    return snapshot_page(p,spec,limit,cursor,lambda:history(tag,seconds,limit,paged=True))

def snapshot_page(p,spec,limit,cursor,fetch):
    with _window_lock:
        for key,record in list(_windows.items()):
            if record[0]<=monotonic():del _windows[key]
        if cursor is None:
            data=fetch()
            if data['connection']!='connected':return data
            session=data.pop('session')
            born=monotonic()+120
            offset=0
        else:
            require(re.fullmatch('[0-9a-f]{32}',cursor) and cursor in _windows,'unknown or expired cursor')
            born,old_spec,session,data,offset=_windows[cursor]
            require(old_spec==spec,'page settings changed')
            try:
                if state(p)!=session:raise Fault('runtime_restarted')
            except Fault as e:
                _windows.clear()
                return dict(connection=str(e))
            del _windows[cursor]
        all_points=data['samples']
        end=min(len(all_points),offset+limit)
        token=None
        if end<len(all_points):
            if len(_windows)>=4:del _windows[next(iter(_windows))]
            token=secrets.token_hex(16)
            _windows[token]=(born,spec,session,data,end)
        return dict(data,samples=all_points[offset:end],offset=offset,total=len(all_points),
                    next_cursor=token,snapshot=True)

def summarize(points,typ,gap_ms,bins):
    """Do not interpolate across missing values or derive a communication state from gaps."""
    accepted=[]
    counts=dict(good=0,nonzero=0,unknown=0,nulls=0)
    duplicates=transitions=longest=gap_count=0
    previous=None
    intervals=[]
    for row in points:
        ms=row['source_ms']
        counts[row['quality']]+=1
        if row['value'] is None:counts['nulls']+=1
        if previous:
            dt=ms-previous['source_ms']
            valid(dt>=0)
            duplicates+=int(dt==0)
            longest=max(longest,dt)
            if gap_ms and dt>gap_ms:
                gap_count+=1
                if len(intervals)<20:
                    intervals.append(dict(start=previous['source_utc'],end=row['source_utc'],duration_ms=dt))
        valid_point=row['quality']=='good' and row['value'] is not None
        if valid_point:
            accepted.append(row)
            if previous and previous['quality']=='good' and previous['value'] is not None and dt>0 and (not gap_ms or dt<=gap_ms):
                transitions+=int(previous['value']!=row['value'])
        previous=row
    stats=dict(good_points=len(accepted),changes_between_adjacent_good_samples=transitions)
    if accepted:
        vals=[r['value'] for r in accepted]
        stats.update(first=vals[0],last=vals[-1])
        if typ=='BOOL':stats.update(true_samples=sum(vals),false_samples=len(vals)-sum(vals))
        else:
            avg=sum(x/len(vals) for x in vals)
            valid(isfinite(avg))
            stats.update(minimum=min(vals),maximum=max(vals),sample_mean=avg)
    buckets=[]
    if points:
        start=points[0]['source_ms']
        span=points[-1]['source_ms']-start+1
        width=max(1,(span+bins-1)//bins)
        for i in range(0,span,width):
            buckets.append(dict(start_ms=start+i,end_ms=start+min(i+width,span)-1,records=0,
                                good_points=0,minimum=None,maximum=None))
        for row in points:
            bucket=buckets[(row['source_ms']-start)//width]
            bucket['records']+=1
            v=row['value']
            if v is not None and row['quality']=='good':
                if bucket['good_points']:
                    bucket['minimum']=min(bucket['minimum'],v)
                    bucket['maximum']=max(bucket['maximum'],v)
                else:bucket.update(minimum=v,maximum=v)
                bucket['good_points']+=1
    return dict(records=len(points),quality=counts,stats=stats,duplicate_timestamps=duplicates,
                largest_interval_ms=longest if len(points)>1 else None,threshold_ms=gap_ms or None,
                gaps=intervals,gap_count=gap_count,buckets=buckets,
                interpretation='Only explicit quality 0 contributes. Gaps may reflect on-change recording.')

def trend(tag,seconds=60,gap_ms=0,bins=20):
    require(0<=gap_ms<=300000 and 1<=bins<=60,'invalid interval or bins')
    data=history(tag,seconds,paged=True)
    if data['connection']!='connected':return data
    data.pop('session')
    try:return dict(data,**summarize(data.pop('samples'),data['type'],gap_ms,bins))
    except (Fault,OverflowError):return dict(connection='invalid_response')

class Observation(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True,allow_inf_nan=False)
    observed_ms:StrictInt=Field(gt=0,lt=253402300799000)
    connected:StrictBool
    value:StrictInt|StrictFloat|StrictBool|None=None
    source_ms:StrictInt|None=Field(default=None,gt=0,lt=253402300799000)
    quality_code:StrictInt|None=Field(default=None,ge=0,lt=2**32)
    counter:StrictInt|None=Field(default=None,ge=0,lt=2**63)
    counter_ms:StrictInt|None=Field(default=None,gt=0,lt=253402300799000)
    counter_quality:StrictInt|None=Field(default=None,ge=0,lt=2**32)

def replay(rows,stale_ms):
    require(1<=len(rows)<=512 and 1<=stale_ms<=86400000,'invalid observation bounds')
    prior_time=0
    prior=None
    windows=[]
    events=[]
    counts={}
    value_changes=advances=disconnects=recoveries=0
    usable=None
    confirmed=None
    for i,r in enumerate(rows):
        require(r.observed_ms>prior_time,'observation timestamps must increase')
        prior_time=r.observed_ms
        require(r.counter is not None or (r.counter_ms is None and r.counter_quality is None),'missing counter value')
        if not r.connected:
            require(all(v is None for v in [r.value,r.source_ms,r.quality_code,r.counter]),'disconnected observations must not carry values')
        changed_link=prior is not None and prior.connected!=r.connected
        if changed_link:
            recoveries+=int(r.connected)
            disconnects+=int(not r.connected)
        if r.connected:
            value=point(dict(value=r.value,sourceTime=r.source_ms,statusCode=r.quality_code),
                        'BOOL' if isinstance(r.value,bool) else 'LREAL',r.observed_ms,stale_ms)
            if prior and prior.connected and prior.value is not None and r.value is not None:
                require(isinstance(prior.value,bool)==isinstance(r.value,bool),'signal type changed')
                value_changes+=int(prior.value!=r.value)
            if r.counter is None:
                usable=confirmed=None
            else:
                rec=point(dict(value=r.counter,sourceTime=r.counter_ms,statusCode=r.counter_quality),'DINT',r.observed_ms,stale_ms)
                if prior and prior.connected and prior.counter is not None and prior.counter<r.counter:advances+=1
                if rec['quality']=='nonzero' or r.counter_ms is None or rec['age_ms']<0:
                    usable=confirmed=None
                elif usable is not None and (r.counter<usable['value'] or r.counter_ms<usable['source_ms'] or
                                          r.counter!=usable['value'] and r.counter_ms==usable['source_ms']):
                    usable=confirmed=None
                elif usable is not None and r.counter>usable['value']:confirmed=r.counter_ms
                if r.counter_ms is not None and rec['quality']!='nonzero' and rec['age_ms']>=0:usable=rec
            state,reason='unknown','no_confirmed_advance'
            if r.value is None:reason='missing_value'
            elif r.quality_code not in (None,0):reason='nonzero_quality'
            elif confirmed is not None:
                state='stale' if r.observed_ms-confirmed>stale_ms else 'fresh'
                reason='source_counter'
            elif r.counter_ms is None:reason='missing_source_metadata'
            counts[value['quality']]=counts.get(value['quality'],0)+1
        else:
            state,reason='disconnected','connection_lost'
            usable=confirmed=None
        if not windows or windows[-1]['state']!=state or windows[-1]['reason']!=reason:
            windows.append(dict(state=state,reason=reason,first=i,last=i,from_ms=r.observed_ms,to_ms=r.observed_ms))
        else:
            windows[-1].update(last=i,to_ms=r.observed_ms)
        if changed_link:events.append(dict(index=i,time_ms=r.observed_ms,connected=r.connected))
        prior=r
    return dict(records=len(rows),duration_ms=rows[-1].observed_ms-rows[0].observed_ms,
                quality=counts,value_changes=value_changes,counter_increases=advances,
                disconnects=disconnects,recoveries=recoveries,connection_events=events,windows=windows,
                scope='Offline observations only. Receipt time is not a source timestamp.')

def raw_points(args,meta,typ,start,end,paged):
    seconds=(end-start)/1000
    def fetch(lo,hi):
        # The MCP sample window includes hi. Runtime uses [startTime, endTime).
        result=post('HistoryReadRaw',**args,parameters=dict(startTime=lo,endTime=hi+1,
        returnBounds=False,returnFirstLastValue=False,resampleInterval=0),
        data=[dict(archiveItemId=meta['archiveItemId'],clientHandle=1)])['data']
        valid(type(result)==list and len(result)==1 and result[0]['archiveItemId']==meta['archiveItemId'])
        page=result[0]
        rows=page.get('values',[])
        valid(type(rows)==list)
        if page.get('statusCode',0)!=0:raise Fault('archive_unavailable')
        return rows,bool(page.get('areMoreValues') or page.get('continuationPoint'))
    if paged:
        rows=complete_window(fetch,start,end)
        more=False
    else:rows,more=fetch(start,end)
    points=[]
    for row in rows:
        valid(type(row)==list and len(row)==3)
        ms,value,code=row
        valid(type(ms)==int and start<=ms<=end)
        point_data=point(dict(sourceTime=ms,value=value,statusCode=code),typ,end,seconds*1000)
        del point_data['freshness']
        points.append(point_data)
    points.sort(key=lambda x:x['source_ms'])
    return points,more

def archive_index(p,tags,args):
    result={}
    anchor=None
    for tag in tags:
        item,typ=p['tags'][tag]
        res=post('GetArchiveItems',**args,items=[archive_address(p,tag)])
        now=res['serverTime']
        instant(now)
        anchor=now if anchor is None else anchor
        entries=res.get('items',[])
        valid(type(entries)==list and len(entries)<=1)
        meta=entries[0] if entries else {}
        code=meta.get('statusCode')
        valid(code is None or type(code)==int)
        row=dict(type=typ,status_code=code,state='unavailable')
        if tag in p.get('instance_archives',{}):
            row.update(instance_id=p['instance_archives'][tag][0],field_path=p['instance_archives'][tag][1])
        if code==0 and cache_id_available(meta):
            if meta.get('type')!=typ:row['state']='type_mismatch'
            else:
                first,last=meta.get('startTime'),meta.get('endTime')
                row.update(state='indexed',first_ms=first or None,last_ms=last or None,
                           first_utc=instant(first) if first else None,last_utc=instant(last) if last else None,
                           last_age_ms=now-last if last else None)
                if first and last:valid(last>=first)
                else:row['state']='no_time_bounds'
        result[tag]=(row,meta)
    return anchor,result

def archive_catalog(tags):
    p=profile()
    require(1<=len(tags)<=16 and len(set(tags))==len(tags) and all(t in p['tags'] for t in tags),'select unique allowed aliases')
    def query(args):
        now,info=archive_index(p,tags,args)
        return dict(server_utc=instant(now),tags={t:r for t,(r,_) in info.items()})
    return observe(p,None,query)

class ArchiveInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    id:StrictInt=Field(gt=0,lt=2**63)
    type:str=Field(pattern='^(BOOL|REAL|LREAL|INT|DINT)$')

class ArchivePath(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    signal:StrictInt=Field(gt=0,lt=2**63)
    provider:StrictInt=Field(gt=0,lt=2**63)
    type:str=Field(pattern='^(BOOL|REAL|LREAL|INT|DINT)$')

def verify_paths(paths,seconds,minimum,max_gap_ms,end_ms):
    require(1<=len(paths)<=3 and len({r.signal for r in paths})==len(paths),'select 1..3 unique signal paths')
    items={}
    for row in paths:
        require(row.signal!=row.provider,'self link')
        for i in [row.signal,row.provider]:
            require(i not in items or items[i].type==row.type,'inconsistent path type')
            items[i]=ArchiveInput(id=i,type=row.type)
    result=archive_check(list(items.values()),seconds,minimum,max_gap_ms,end_ms)
    if 'checks' not in result:return result
    index={r['id']:r for r in result['checks']}
    entries=[]
    for r in paths:
        target,source=index[r.signal],index[r.provider]
        status=('both' if source['passed'] else 'signal_only') if target['passed'] else (
                'provider_only' if source['passed'] else 'neither')
        entries.append(dict(signal=r.signal,provider=r.provider,signal_alias=target['alias'],provider_alias=source['alias'],
                            confirmed=status,signal_passed=target['passed'],provider_passed=source['passed']))
    return dict(result,paths=entries,signals_passed=all(r['signal_passed'] for r in entries),
                scope='One read window. Confirmation only covers sample counts and quality. Paths supplied by caller. No equality, causality or safe substitution inferred.')

def check_points(points,start,end,minimum,max_gap_ms):
    from collections import Counter
    times=Counter(p['source_ms'] for p in points)
    good=[p['source_ms'] for p in points if p['quality']=='good' and p['value'] is not None and times[p['source_ms']]==1]
    stamps=[start,*sorted(good),end]
    gap=max(b-a for a,b in zip(stamps,stamps[1:]))
    issues=[]
    if not points:issues.append('empty_window')
    if any(n>1 for n in times.values()):issues.append('duplicate_timestamp')
    if any(p['value'] is None for p in points):issues.append('null_value')
    stops=[p['source_ms'] for p in points if p.get('quality_code')==0x00A80000]
    if stops:issues.append('shutdown_marker')
    if any(p['quality']!='good' and p.get('quality_code')!=0x00A80000 for p in points):issues.append('unconfirmed_quality')
    if len(good)<minimum:issues.append('insufficient_good_samples')
    if max_gap_ms is not None and gap>max_gap_ms:issues.append('gap_over_limit')
    return dict(records=len(points),unique_good=len(good),largest_gap_ms=gap,issues=issues,
                shutdown_markers=len(stops),last_shutdown_ms=max(stops,default=None),
                passed=not issues,latest_good_utc=instant(max(good)) if good else None)

def archive_check(expected,seconds,minimum,max_gap_ms,end_ms=None,include_receipt=False):
    require(1<=len(expected)<=6 and len({x.id for x in expected})==len(expected),'select 1..6 unique archive inputs')
    require(1<=seconds<=300 and 1<=minimum<=1000 and (max_gap_ms is None or 1<=max_gap_ms<=seconds*1000),
            'invalid archive check bounds')
    p=profile()
    approved={(i,typ):tag for tag,(i,typ) in p['tags'].items()}
    require(all((x.id,x.type) in approved for x in expected),'archive ID or type not in profile')
    tags=[approved[(x.id,x.type)] for x in expected]
    if include_receipt:require(set(tags)<=set(p.get('instance_archives',{})),'select only approved instance fields')
    def query(args):
        now,info=archive_index(p,tags,args)
        end=archive_end(end_ms,now,seconds)
        start=end-seconds*1000
        observations={}
        results=[]
        for x,tag in zip(expected,tags,strict=True):
            row,meta=info[tag]
            evidence=dict(id=x.id,type=x.type,alias=tag,index_state=row['state'])
            if row['state']!='indexed':
                evidence.update(passed=False,issues=[row['state']])
            else:
                lo,hi=max(start,row['first_ms']),min(end,row['last_ms'])
                points=[]
                if lo<=hi:points,_=raw_points(args,meta,x.type,lo,hi,True)
                if include_receipt:observations[tag]=points
                evidence.update(check_points(points,start,end,minimum,max_gap_ms))
            results.append(evidence)
        passed=all(r['passed'] for r in results)
        table=dict(pens=[dict(tag=t,mode='exact') for t in tags],seconds=seconds,end_ms=end) if passed else None
        extra={}
        if include_receipt and passed:
            if __package__:from . import archive_receipt
            else:import archive_receipt
            extra['receipt']=archive_receipt.seal(p,observations,start,end)
        return dict(**extra,passed=passed,checks=results,start=instant(start),end=instant(end),start_ms=start,end_ms=end,trend_table_arguments=table,
                    min_good=minimum,max_gap_ms=max_gap_ms,scope='Approved signal IDs and types only. No revision identity, interpolation or source freshness inference.')
    return observe(p,None,query)

def feedback_edges(reference,feedback,timeout,max_gap):
    """Match documented sample transitions. The next reference edge ends a response window."""
    from collections import Counter
    from bisect import bisect_left
    def times(rows):
        counts=Counter(p['source_ms'] for p in rows)
        stamps=[p['source_ms'] for p in rows]
        usable=[counts[t]==1 and p['quality']=='good' and type(p['value'])==bool for t,p in zip(stamps,rows)]
        return stamps,usable
    rt,rok=times(reference)
    ft,fok=times(feedback)
    events=[]
    skipped=0
    for i in range(1,len(rt)):
        if not (rok[i-1] and rok[i]) or rt[i]-rt[i-1]>max_gap:
            skipped+=1
            continue
        target=reference[i]['value']
        if target==reference[i-1]['value']:continue
        t=rt[i]
        deadline=t+timeout
        # Never cross an uncertain reference segment or the next change.
        stop=t+max_gap+1
        for k in range(i+1,len(rt)):
            if not rok[k] or rt[k]-rt[k-1]>max_gap or reference[k]['value']!=target:
                stop=min(stop,rt[k])
                break
            stop=rt[k]+max_gap+1
        j=bisect_left(ft,t)
        result=dict(reference_utc=instant(t),target=target,outcome='insufficient_evidence',delay_ms=None)
        events.append(result)
        if j==0 or not fok[j-1] or t-ft[j-1]>max_gap:continue
        if feedback[j-1]['value']==target:
            result['outcome']='previously_matching'
            continue
        for k in range(j,len(ft)):
            if not fok[k] or ft[k]-ft[k-1]>max_gap:break
            if ft[k]>=stop:
                if stop<=deadline:result['outcome']='window_cut'
                break
            if feedback[k]['value']==target:
                result.update(outcome='within_timeout' if ft[k]<=deadline else 'late',
                              delay_ms=ft[k]-t,feedback_utc=instant(ft[k]))
                break
            if ft[k]>=deadline:
                result['outcome']='not_observed_by_deadline'
                break
    delays=[e['delay_ms'] for e in events if e['delay_ms'] is not None]
    return dict(reference_edges=len(events),skipped_reference_intervals=skipped,
        counts=dict(Counter(e['outcome'] for e in events)),longest_observed_ms=max(delays,default=None),
        events=events[-50:],truncated=len(events)>50,
        scope='Archived BOOL transitions only. Timing reflects stored samples, not physical actuation or causality.')

def feedback_review(reference,feedback,seconds,timeout,max_gap):
    p=profile()
    tags=[reference,feedback]
    require(reference!=feedback and all(t in p['tags'] and p['tags'][t][1]=='BOOL' for t in tags),
            'select two distinct approved BOOL tags')
    require(1<=seconds<=300 and 1<=timeout<=max_gap<=seconds*1000,'invalid feedback timing bounds')
    def query(args):
        end,info=archive_index(p,tags,args)
        start=end-seconds*1000
        rows=[]
        metadata={}
        for name in tags:
            record,meta=info[name]
            points=[]
            if record['state']=='indexed':
                lo,hi=max(start,record['first_ms']),min(end,record['last_ms'])
                if lo<=hi:points,_=raw_points(args,meta,'BOOL',lo,hi,True)
            rows.append(points)
            metadata[name]=dict(state=record['state'],records=len(points))
        return dict(start=instant(start),end=instant(end),tags=metadata,timeout_ms=timeout,max_gap_ms=max_gap,
                    **feedback_edges(*rows,timeout,max_gap))
    return observe(p,None,query)

def counter_intervals(points,start,end,max_gap,modulus,rate):
    from collections import Counter
    from math import fsum
    stamps=Counter(p['source_ms'] for p in points)
    skipped=Counter()
    findings=[]
    deltas=[]
    covered=0
    for left,right in zip(points,points[1:]):
        a,b=left['source_ms'],right['source_ms']
        valid(start<=a<=b<=end)
        dt=b-a
        old,new=left['value'],right['value']
        possible=None
        if stamps[a]>1 or stamps[b]>1:reason='duplicate_time'
        elif left['quality']!='good' or right['quality']!='good' or old is None or new is None:reason='invalid_sample'
        elif dt>max_gap:reason='gap'
        elif min(old,new)<0 or (modulus is not None and max(old,new)>=modulus):reason='outside_range'
        elif new<old:
            reason='decrease'
            if modulus is not None:
                allowance=rate*dt/1000
                if allowance>=modulus:reason='ambiguous_wrap_count'
                elif modulus-old+new<=allowance:
                    possible=modulus-old+new
                    reason='possible_rollover'
        elif modulus is not None and rate*dt/1000>=modulus:reason='ambiguous_wrap_count'
        elif rate is not None and new-old>rate*dt/1000:reason='rate_exceeded'
        else:
            deltas.append(new-old)
            covered+=dt
            continue
        skipped[reason]+=1
        findings.append(dict(start=instant(a),end=instant(b),milliseconds=dt,reason=reason,
                             possible_single_wrap_delta=possible))
    total=fsum(deltas) if deltas else None
    valid(total is None or isfinite(total))
    return dict(records=len(points),accepted_intervals=len(deltas),covered_ms=covered,
                uncovered_ms=end-start-covered,accepted_increase=total,excluded=dict(skipped),
                complete=covered==end-start and not findings,issues=findings[-50:],truncated=len(findings)>50,
                scope='Non-decreasing observed intervals only. No extrapolation, reset correction or assumed rollover.')

def counter_review(tag,seconds,max_gap,modulus,rate):
    p=profile()
    require(tag in p['tags'] and p['tags'][tag][1]!='BOOL','select an approved numeric counter')
    require(1<=seconds<=300 and 1<=max_gap<=300000,'invalid counter window')
    require(rate is None or 0<rate<=1e30,'positive maximum rate required')
    require(modulus is None or (0<modulus<=1e30 and rate is not None),'a positive modulus requires a maximum rate')
    def query(args):
        end,info=archive_index(p,[tag],args)
        start=end-seconds*1000
        row,meta=info[tag]
        points=[]
        if row['state']=='indexed':
            lo,hi=max(start,row['first_ms']),min(end,row['last_ms'])
            if lo<=hi:points,_=raw_points(args,meta,row['type'],lo,hi,True)
        return dict(tag=tag,index_state=row['state'],start=instant(start),end=instant(end),
                    **counter_intervals(points,start,end,max_gap,modulus,rate))
    return observe(p,None,query)

class ChangeColumn(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    tag:str=Field(min_length=1,max_length=48)
    primary:StrictBool=True
    mode:str=Field(default='exact',pattern='^(exact|last)$')

def change_rows(columns,series,deadband,max_hold):
    from bisect import bisect_left,bisect_right
    times=[]
    for ms in sorted({v['source_ms'] for c in columns if c.primary for v in series[c.tag]}):
        if not times or ms-times[-1]>deadband:times.append(ms)
    if len(times)>2048:raise Fault('archive_too_dense')
    rows=[dict(time_ms=t,utc=instant(t),cells={}) for t in times]
    for c in columns:
        samples=series[c.tag]
        stamps=[r['source_ms'] for r in samples]
        cursor=0
        for t,row in zip(times,rows,strict=True):
            if c.mode=='exact':
                left=max(cursor,bisect_left(stamps,t-deadband))
                cursor=right=bisect_right(stamps,t+deadband)
            else:
                right=bisect_right(stamps,t)
                left=bisect_left(stamps,stamps[right-1]) if right else 0
            cell=dict(origin='missing',value=None)
            if right-left>1:
                cell.update(origin='ambiguous',candidates=right-left)
            elif left<right:
                sample=samples[left]
                offset=stamps[left]-t
                cell.update(offset_ms=offset,source_ms=stamps[left],source_quality=sample['quality'])
                if c.mode=='last' and -offset>max_hold:cell.update(origin='expired')
                elif sample['quality']!='good' or sample['value'] is None:cell.update(origin='invalid')
                else:
                    origin='exact' if offset==0 else 'held' if c.mode=='last' else 'within_deadband'
                    cell.update(value=sample['value'],origin=origin)
            row['cells'][c.tag]=cell
    return rows

def change_preview(columns,seconds,deadband,max_hold,limit,cursor,end_ms=None):
    p=profile()
    tags=[c.tag for c in columns]
    require(1<=len(tags)<=6 and len(set(tags))==len(tags) and all(t in p['tags'] for t in tags)
            and any(c.primary for c in columns),'select 1..6 distinct allowed aliases including a primary column')
    require(1<=seconds<=300 and 0<=deadband<=seconds*1000 and 1<=max_hold<=300000 and 1<=limit<=100,
            'invalid change preview settings')
    spec=('changes',tuple((c.tag,c.mode,c.primary) for c in columns),seconds,deadband,max_hold,limit,end_ms,p)
    def query(args):
        now,info=archive_index(p,tags,args)
        end=archive_end(end_ms,now,seconds)
        start=end-seconds*1000
        series={}
        metadata={}
        for c in columns:
            record,meta=info[c.tag]
            points=[]
            if record['state']=='indexed':
                lo,hi=max(start,record['first_ms']),min(end,record['last_ms'])
                if lo<=hi:points,_=raw_points(args,meta,record['type'],lo,hi,True)
            series[c.tag]=points
            metadata[c.tag]=dict(mode=c.mode,primary=c.primary,state=record['state'],records=len(points),**sample_evidence(points))
        rows=change_rows(columns,series,deadband,max_hold)
        return dict(start_ms=start,end_ms=end,start_utc=instant(start),end_utc=instant(end),columns=metadata,samples=rows,session=state(p),
                    deadband_ms=deadband,max_hold_ms=max_hold,
                    scope='Earliest primary timestamp anchors each group. Exact candidates within tolerance are consumed once. Last uses only records at or before the anchor. Missing and ambiguous cells are null.')
    data=snapshot_page(p,spec,limit,cursor,lambda:observe(p,None,query))
    if 'samples' in data:data['rows']=data.pop('samples')
    return data

class TablePen(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    tag:str=Field(min_length=1,max_length=48)
    mode:str=Field(default='exact',pattern='^(exact|step|line)$')

def table_cells(values,times,mode,max_gap):
    from bisect import bisect_left
    from collections import defaultdict
    groups=defaultdict(list)
    for row in values:groups[row['source_ms']].append(row)
    stamps=sorted(groups)
    def cell(t):
        idx=bisect_left(stamps,t)
        if idx<len(stamps) and stamps[idx]==t:
            if len(groups[t])!=1:return dict(origin='duplicate',value=None,count=len(groups[t]))
            point=groups[t][0]
            return dict(origin='exact',value=point['value'],quality=point['quality'],quality_code=point['quality_code'],
                        usable=point['quality']=='good' and point['value'] is not None)
        if mode=='exact' or not idx or (mode=='line' and idx==len(stamps)):
            return dict(origin='missing',value=None)
        anchors=[stamps[idx-1]]
        if mode=='line':anchors.append(stamps[idx])
        if any(len(groups[s])!=1 for s in anchors):return dict(origin='duplicate_anchor',value=None)
        rows=[groups[s][0] for s in anchors]
        if any(r['quality']!='good' or r['value'] is None for r in rows):
            return dict(origin='invalid_anchor',value=None)
        if max(t,anchors[-1])-anchors[0]>max_gap:return dict(origin='gap',value=None)
        v=rows[0]['value']
        if mode=='line':
            ratio=(t-anchors[0])/(anchors[1]-anchors[0])
            v=(1-ratio)*v+ratio*rows[1]['value']
            if not isfinite(v):return dict(origin='overflow',value=None)
        return dict(origin=mode,value=v,anchor_ms=anchors,estimated=True)
    return [cell(t) for t in times]

def table_rows(pens,points,start,end,step,max_gap):
    if step:
        times=range(start,end+1,step)
    else:times=sorted({row['source_ms'] for series in points.values() for row in series})
    if len(times)>2048:raise Fault('archive_too_dense')
    rows=[dict(time_ms=t,utc=instant(t),cells={}) for t in times]
    for pen in pens:
        cells=table_cells(points[pen.tag],times,pen.mode,max_gap)
        for row,cell in zip(rows,cells):row['cells'][pen.tag]=cell
    return rows

def table_csv(tags,rows,header,localized):
    import csv,io
    # Headers use only validated aliases. No free-form descriptions or messages are exported.
    valid(all(re.fullmatch('[A-Za-z][A-Za-z0-9_]{0,47}',name) for name in tags))
    buf=io.StringIO(newline='')
    writer=csv.writer(buf,delimiter=';' if localized else ',',lineterminator='\r\n')
    fields=('value','origin','quality','quality_code','usable','anchor_before_ms','anchor_after_ms')
    if header:writer.writerow(['utc','time_ms']+[t+'.'+key for t in tags for key in fields])
    for row in rows:
        line=[instant(row['time_ms']),row['time_ms']]
        for t in tags:
            cell=row['cells'][t]
            value=cell['value']
            if type(value)==bool:value=int(value)
            valid(value is None or type(value) in (int,float) and isfinite(value))
            if localized and type(value)==float:value=str(value).replace('.',',')
            stamps=cell.get('anchor_ms',[])
            line.extend((value,cell['origin'],cell.get('quality'),cell.get('quality_code'),
                         int(cell['usable']) if 'usable' in cell else None,
                         stamps[0] if stamps else None,stamps[1] if len(stamps)>1 else None))
        writer.writerow(line)
    return buf.getvalue()

def sample_evidence(rows):
    from hashlib import sha256
    data=[[r['source_ms'],r['value'],r['quality'],r.get('quality_code')] for r in rows]
    return dict(samples_sha256=sha256(json.dumps(data,allow_nan=False,separators=(',',':')).encode()).hexdigest(),
                first_sample_ms=data[0][0] if data else None,last_sample_ms=data[-1][0] if data else None)

def archive_end(end_ms,now,seconds):
    if end_ms is None:return now
    require(type(end_ms)==int and seconds*1000<end_ms<=now,'end_ms must be a past UTC millisecond timestamp with a valid start')
    return end_ms

def trend_table(pens,seconds,step_ms,max_gap_ms,limit,cursor,output='rows',end_ms=None):
    require(output in ('rows','csv','csv_ru'),'invalid table format')
    p=profile()
    tags=[pen.tag for pen in pens]
    require(1<=len(tags)<=6 and len(set(tags))==len(tags) and all(t in p['tags'] for t in tags),
            'select 1..6 distinct approved tags')
    require(all(pen.mode!='line' or p['tags'][pen.tag][1]!='BOOL' for pen in pens),'cannot interpolate BOOL')
    require(1<=seconds<=300 and 1<=limit<=100 and 1<=max_gap_ms<=300000,'invalid table limits')
    require(step_ms==0 or 1<=step_ms<=seconds*1000 and seconds*1000//step_ms<2048,'invalid step or too many table rows')
    spec=('table',tuple((x.tag,x.mode) for x in pens),seconds,step_ms,max_gap_ms,limit,output,end_ms,p)
    def query(args):
        now,info=archive_index(p,tags,args)
        end=archive_end(end_ms,now,seconds)
        start=end-seconds*1000
        series={}
        metadata={}
        for pen in pens:
            record,meta=info[pen.tag]
            points=[]
            if record['state']=='indexed':
                lo,hi=max(start,record['first_ms']),min(end,record['last_ms'])
                if lo<=hi:points,_=raw_points(args,meta,record['type'],lo,hi,True)
            series[pen.tag]=points
            metadata[pen.tag]=dict(mode=pen.mode,state=record['state'],records=len(points),type=record['type'])
        rows=table_rows(pens,series,start,end,step_ms,max_gap_ms)
        return dict(start_ms=start,end_ms=end,start_utc=instant(start),end_utc=instant(end),pens=metadata,samples=rows,session=state(p),
                    step_ms=step_ms,max_gap_ms=max_gap_ms,
                    scope='Step and line cells are estimates from in-window samples. Only exact cells carry source quality.')
    data=snapshot_page(p,spec,limit,cursor,lambda:observe(p,None,query))
    if 'samples' in data:
        data['output']=output
        page=data.pop('samples')
        data['page_rows']=len(page)
        if output=='rows':data['rows']=page
        else:
            header=data['offset']==0
            data.update(csv=table_csv(tags,page,header,output=='csv_ru'),header=header)
    return data

class NumericCondition(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True,allow_inf_nan=False)
    op:str=Field(pattern='^(EqualTo|NotEqualTo|GreaterThan|GreaterThanOrEqualTo|LessThan|LessThanOrEqualTo)$')
    value:StrictInt|StrictFloat=Field(ge=-1e12,le=1e12)

def select_numeric(points,conditions):
    from collections import Counter
    from math import fsum
    import operator
    operators=dict(EqualTo=operator.eq,NotEqualTo=operator.ne,GreaterThan=operator.gt,GreaterThanOrEqualTo=operator.ge,
                   LessThan=operator.lt,LessThanOrEqualTo=operator.le)
    counts=Counter(p['source_ms'] for p in points)
    values=[]
    excluded=0
    failed=[0]*len(conditions)
    for row in points:
        value=row['value']
        if counts[row['source_ms']]!=1 or row['quality']!='good' or type(value) not in (float,int):
            excluded+=1
            continue
        rejected=False
        for index,condition in enumerate(conditions):
            if not operators[condition.op](value,condition.value):
                failed[index]+=1
                rejected=True
        if not rejected:values.append(value)
    value_sum=fsum(values) if values else None
    valid(value_sum is None or isfinite(value_sum))
    return dict(rows=len(points),excluded=excluded,matched=len(values),rejected=len(points)-len(values)-excluded,
        failed_per_condition=failed,matched_sum=value_sum,matched_mean=value_sum/len(values) if values else None)

def filter_preview(signal,conditions,seconds):
    require(1<=seconds<=300 and 1<=len(conditions)<=8,'select 1..8 conditions and a window up to 300 seconds')
    p=profile()
    names=[k for k,(i,t) in p['tags'].items() if i==signal and t!='BOOL']
    require(len(names)==1,'expected an approved numeric signal ID')
    name=names[0]
    def query(args):
        end,info=archive_index(p,names,args)
        start=end-seconds*1000
        row,meta=info[name]
        points=[]
        if row['state']=='indexed':
            lo,hi=max(start,row['first_ms']),min(end,row['last_ms'])
            if lo<=hi:points,_=raw_points(args,meta,row['type'],lo,hi,True)
        return dict(tag=name,type=row['type'],index_state=row['state'],start=instant(start),end=instant(end),
                    scope='Raw approved archive values only. No report script, resampling, client rendering or revision comparison.',
                    **select_numeric(points,conditions))
    return observe(p,None,query)

def paired_trends(reference,measured,gain,bias,tolerance,minimum):
    from collections import Counter,defaultdict
    from decimal import Decimal,localcontext
    groups=defaultdict(lambda:[[],[]])
    for side,points in enumerate((reference,measured)):
        for row in points:groups[row['source_ms']][side].append(row)
    skipped=Counter()
    pairs=outside=0
    peak=first=last=None
    examples=[]
    with localcontext() as ctx:
        ctx.prec=96
        factor,zero,band=[Decimal(str(x)) for x in (gain,bias,tolerance)]
        for stamp,(left,right) in sorted(groups.items()):
            if len(left)>1 or len(right)>1:
                skipped['duplicate']+=1
                continue
            if not left or not right:
                skipped['missing_reference' if not left else 'missing_measured']+=1
                continue
            x,y=left[0],right[0]
            if any(r['quality']!='good' or r['value'] is None for r in (x,y)):
                skipped['invalid_sample']+=1
                continue
            if any(abs(r['value'])>1e30 or 0<abs(r['value'])<1e-15 for r in (x,y)):
                skipped['outside_numeric_range']+=1
                continue
            expected=Decimal(str(x['value']))*factor+zero
            residual=Decimal(str(y['value']))-expected
            pairs+=1
            if first is None:first=stamp
            last=stamp
            if peak is None or abs(residual)>peak:peak=abs(residual)
            if abs(residual)>band:
                outside+=1
                if len(examples)<10:
                    examples.append(dict(source_ms=stamp,reference=x['value'],measured=y['value'],
                                         expected=float(expected),residual=float(residual)))
    verdict='deviation' if outside else 'insufficient_pairs' if pairs<minimum else 'within_tolerance'
    return dict(verdict=verdict,paired=pairs,outside=outside,minimum_met=pairs>=minimum,
                first_pair_ms=first,last_pair_ms=last,peak_absolute_error=None if peak is None else float(peak),
                skipped_timestamps=dict(skipped),timestamps=len(groups),examples=examples,more=outside>len(examples))

def trend_compare(reference,measured,gain,bias,tolerance,seconds,minimum):
    p=profile()
    tags=[reference,measured]
    require(reference!=measured and all(t in p['tags'] and p['tags'][t][1]!='BOOL' for t in tags),
            'select two distinct approved numeric tags')
    require(1<=seconds<=300 and 1<=minimum<=1000,'invalid comparison interval or minimum pair count')
    require(all(type(x) in (int,float) and (x==0 or 1e-12<=abs(x)<=1e12) for x in (gain,bias,tolerance))
            and gain!=0 and tolerance>=0,'invalid gain, offset or absolute tolerance')
    def query(args):
        end,info=archive_index(p,tags,args)
        start=end-seconds*1000
        rows=[]
        metadata={}
        for name in tags:
            record,meta=info[name]
            points=[]
            if record['state']=='indexed':
                lo,hi=max(start,record['first_ms']),min(end,record['last_ms'])
                if lo<=hi:points,_=raw_points(args,meta,record['type'],lo,hi,True)
            rows.append(points)
            metadata[name]=dict(state=record['state'],records=len(points))
        return dict(start=instant(start),end=instant(end),tags=metadata,reference=reference,measured=measured,
                    gain=gain,bias=bias,absolute_tolerance=tolerance,min_pairs=minimum,
                    **paired_trends(*rows,gain,bias,tolerance,minimum),
                    scope='Only unique good pairs at identical source timestamps. No interpolation or claim of continuous coverage.')
    return observe(p,None,query)

def trend_set(tags,seconds,bins):
    p=profile()
    require(1<=len(tags)<=6 and len(set(tags))==len(tags) and all(t in p['tags'] for t in tags),'select 1..6 allowed aliases')
    require(1<=seconds<=300 and 1<=bins<=60,'invalid interval or bins')
    def query(args):
        end,info=archive_index(p,tags,args)
        start=end-seconds*1000
        width=(end-start+1+bins-1)//bins
        axis=[dict(from_ms=i,to_ms=min(i+width-1,end)) for i in range(start,end+1,width)]
        out={}
        for tag,(record,meta) in info.items():
            out[tag]=dict(record,buckets=[])
            if record['state']!='indexed':continue
            lo=max(start,record['first_ms'] or start)
            points=[]
            if lo<=end and (not record['last_ms'] or record['last_ms']>=lo):
                points,_=raw_points(args,meta,record['type'],lo,end,True)
            series=[dict(samples=0,good=0,minimum=None,maximum=None,last=None) for _ in axis]
            for x in points:
                b=series[(x['source_ms']-start)//width]
                b['samples']+=1
                v=x['value']
                if x['quality']!='good' or v is None:continue
                b['minimum']=v if not b['good'] else min(b['minimum'],v)
                b['maximum']=v if not b['good'] else max(b['maximum'],v)
                b['good']+=1
                b['last']=v
            out[tag].update(buckets=series,records=len(points),state='observed' if points else 'empty')
        return dict(start_utc=instant(start),end_utc=instant(end),axis=axis,tags=out,
                    scope='Same server time interval. No interpolation. Last, min and max use explicit quality 0 only.')
    return observe(p,None,query)

def object_filter(by_object,object_path):
    if object_path is None:return by_object
    require(1<=len(object_path)<=512 and object_path.isprintable() and object_path==object_path.strip(),
            'invalid archive object path')
    return True

def alarm_history(seconds=60,limit=100,min_severity=0,*,pages=1,summary=False,cycles=False,repeats=None,
                  by_object=False,object_path=None,end_ms=None):
    scoped=object_filter(by_object,object_path)
    require(1<=pages<=8 and limit*pages<=800,'invalid event page budget')
    if repeats is not None:
        interval,count=repeats
        require(1<=interval<=seconds*1000 and 2<=count<=pages*limit,'invalid repeat interval or threshold')
    p=profile()
    require(1<=seconds<=3600 and 1<=limit<=200 and 0<=min_severity<=65535,'invalid alarm window')
    def query(args):
        now=archive_end(end_ms,int(datetime.now(timezone.utc).timestamp()*1000),seconds)
        lo=now-seconds*1000
        return event_window(args,lo,now,limit,min_severity,pages,summary,'local UTC',cycles=cycles,repeats=repeats,
                            scoped=scoped,object_path=object_path)
    return observe(p,None,query)

def archive_health(data):
    error=data.get('errorConnectionCode')
    detail=data.get('errorConnectionText','')
    size=data.get('currentArchiveSize')
    projected=data.get('projectedArchiveOverflowDate')
    now=data.get('serverTime')
    valid(error is None or type(error)==int and -(2**31)<=error<2**32)
    valid(type(detail)==str and (size is None or type(size)==int and 0<=size<2**63))
    valid(now is None or type(now)==int and 0<now<253402300799000)
    valid(projected is None or type(projected)==int and 0<=projected<253402300799000)
    health='error' if error or detail.strip() else 'connected' if error==0 else 'unknown'
    delta=projected-now if projected and now and health=='connected' else None
    return dict(archive_connection=health,archive_error_code=error,size_bytes=size,
        server_utc=instant(now) if now else None,projected_overflow_utc=instant(projected) if projected else None,
        forecast='unknown' if delta is None else 'due' if delta<=0 else 'projected',remaining_ms=delta)

def probe_event_archive(args,p,seconds):
    # Use one fixed field. Do not expose events, database details or continuation data.
    # GetState can omit serverTime. Use the archive clock for an approved tag.
    now,_=archive_index(p,[next(iter(p['tags']))],args)
    start=now-seconds*1000
    data=post('GetArchivedEvents',**args,archiveId=p['event_archive'],
              fields=[dict(name='Time',type='DATE_AND_TIME')],filter='',taskId=0,path='',
              startTime=start,endTime=now+1,inverse=True,maxRecs=1,maxSize=262144)
    records=data.get('recs',[])
    valid(type(records)==list and len(records)<=1)
    valid(type(data.get('hasMore',False))==bool and (records or not data.get('hasMore')))
    result=dict(read='empty_window',window_seconds=seconds,as_of_utc=instant(now))
    if records:
        row=records[0]
        valid(type(row)==list and len(row)==1 and type(row[0])==int and start<=row[0]<=now)
        result.update(read='record_observed',latest_utc=instant(row[0]),latest_age_ms=now-row[0])
    return result

def event_archive_state(seconds=60):
    require(type(seconds)==int and 1<=seconds<=3600,'invalid archive window')
    p=profile()
    require('event_archive' in p,'event archive not configured')
    def query(args):
        try:
            result=archive_health(post('GetEventsArchiveState',**args,archiveId=p['event_archive']))
        except Fault as exc:
            reason=str(exc)
            if not (reason.startswith('GetEventsArchiveState_error_') or reason in ('http_error','access_denied')):
                raise
            result=dict(archive_connection='unknown',forecast='unknown',method_error=reason)
            if reason!=f'GetEventsArchiveState_error_{0x80750000}':
                return dict(result,read='not_attempted')
            result['method_status']='BadMethodInvalid'
        try:
            return dict(result,**probe_event_archive(args,p,seconds))
        except Fault as exc:
            reason=str(exc)
            if reason.startswith(('GetArchivedEvents_error_','GetArchiveItems_error_')) or reason in ('http_error','access_denied'):
                return dict(result,read='failed',read_error=reason)
            raise
    return observe(p,None,query)

class AlarmExpectation(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    message:str=Field(min_length=1,max_length=180)
    severity:StrictInt=Field(ge=0,le=65535)
    object_path:str|None=Field(default=None,min_length=1,max_length=512)

def compare_alarms(expected,window):
    groups={}
    scoped=any(item.object_path is not None for item in expected)
    elsewhere=set()
    unresolved=set()
    for item in expected:
        entry=dict(message=item.message,expected_severity=item.severity,activated=0,cleared=0,observed=set())
        if scoped:entry['object_path']=item.object_path
        groups[item.message,item.object_path]=entry
    for event in window['records']:
        path=event.get('object_path') if scoped else None
        if scoped and event['event'] in ('activated','cleared'):
            (elsewhere if path else unresolved).add(event['message'])
        row=groups.get((event['message'],path))
        if row is None or event['event'] not in ('activated','cleared'):continue
        row[event['event']]+=1
        row['observed'].add(event['severity'])
    for row in groups.values():
        observed=sorted(row.pop('observed'))
        row['observed_severities']=observed[:16]
        row['severities_truncated']=len(observed)>16
        if len(observed)>1:row['result']='conflicting_priorities'
        elif observed and row['expected_severity']!=observed[0]:row['result']='wrong_priority'
        elif window['possibly_more']:row['result']='incomplete_window'
        elif row['message'] in unresolved:row['result']='unresolved_object'
        elif not observed and row['message'] in elsewhere:row['result']='other_object_only'
        elif not observed:row['result']='not_observed'
        elif not row['activated']:row['result']='clear_only'
        else:row['result']='matched'
    result={k:v for k,v in window.items() if k!='records'}
    return dict(result,passed=all(r['result']=='matched' for r in groups.values()),
                checks=list(groups.values()),scope='Exact labels and parent paths. Source tags and current state are not verified.' if scoped else
                'Exact archive labels. Equipment identity and live state are not verified.')

def alarm_check(expected,seconds,page_size,pages,end_ms=None):
    scoped=any(x.object_path is not None for x in expected)
    if scoped:require(all(object_filter(False,x.object_path) for x in expected),'provide object_path for every expectation')
    require(1<=len(expected)<=32 and len({(x.message.casefold(),x.object_path) for x in expected})==len(expected)
            and all(x.message.isprintable() and x.message==x.message.strip() for x in expected),
            'select 1..32 unique plain alarm messages')
    result=alarm_history(seconds,page_size,0,pages=pages,by_object=scoped,end_ms=end_ms)
    if result.get('connection')!='connected':return result
    return compare_alarms(expected,result)

def object_overlap(intervals):
    """Summarize only complete cycles. Collapse intervals by owning path before intersecting."""
    from itertools import combinations
    events={}
    merged={}
    owners=[]
    for path,times in sorted(intervals.items()):
        spans=[]
        for lo,hi in sorted(times):
            if lo>=hi:continue
            if spans and lo<=spans[-1][1]:
                spans[-1]=(spans[-1][0],max(hi,spans[-1][1]))
            else:spans.append((lo,hi))
        merged[path]=spans
        for lo,hi in spans:
            events[lo]=events.get(lo,0)+1
            events[hi]=events.get(hi,0)-1
        owners.append(dict(object_path=path,paired_cycles=len(times),intervals=len(spans),
                           active_ms=sum(b-a for a,b in spans),longest_ms=max((b-a for a,b in spans),default=0)))
    depth=peak=union=overlap=last=0
    for t,delta in sorted(events.items()):
        if depth>0:union+=t-last
        if depth>1:overlap+=t-last
        depth+=delta
        peak=max(peak,depth)
        last=t
    pairs=[]
    for first,second in combinations(merged,2):
        left,right=merged[first],merged[second]
        i=j=total=count=longest=0
        while i<len(left) and j<len(right):
            a,b=left[i]
            c,d=right[j]
            dt=min(b,d)-max(a,c)
            if dt>0:
                total+=dt
                count+=1
                longest=max(longest,dt)
            if b<=d:i+=1
            if d<=b:j+=1
        if total:pairs.append((total,first,second,count,longest))
    pairs.sort(key=lambda x:(-x[0],x[1],x[2]))
    owners.sort(key=lambda r:(-r['active_ms'],r['object_path']))
    return dict(peak_objects=peak,any_active_ms=union,multiple_objects_ms=overlap,
        single_object_ms=union-overlap,object_count=len(owners),objects=owners[:25],objects_truncated=len(owners)>25,
        pair_count=len(pairs),pairs_truncated=len(pairs)>25,
        pairs=[dict(first=a,second=b,overlap_ms=t,intervals=n,longest_ms=m) for t,a,b,n,m in pairs[:25]],
        scope='Complete pairs only. Per-object unions, half-open intervals. Pair totals overlap when three or more objects are active.')

def alarm_cycles(rows,window,pages,scoped=False):
    """Match only unambiguous pairs. Times are integer milliseconds on half-open intervals."""
    pairs={}
    issues=dict(other=0,missing_key=0,missing_activation=0,missing_clear=0,ambiguous=0)
    for r in rows:
        event=r['event']
        if event=='other':
            issues['other']+=1
            continue
        start=r['timestamp'] if event=='activated' else r['active_since']
        if (not r['message'].strip() or not start or
            (event=='cleared' and r['duration_ms'] is None) or
            (event=='activated' and r['active_since'] not in (None,start))):
            issues['missing_key']+=1
            continue
        key=(r['object_path'],r['archive_alarm']) if scoped else None
        if scoped and None in key:
            issues['missing_key']+=1
            continue
        group=pairs.setdefault((r['message'],r['severity'],start,key),{'activated':[],'cleared':[]})
        group[event].append(r)
    cycles=[]
    intervals={}
    deltas={}
    for (label,severity,start,key),pair in pairs.items():
        a,b=pair['activated'],pair['cleared']
        if len(a)>1 or len(b)>1:
            issues['ambiguous']+=len(a)+len(b)
        elif not a:issues['missing_activation']+=1
        elif not b:issues['missing_clear']+=1
        else:
            lo,hi=a[0]['event_ms'],b[0]['event_ms']
            cycles.append(dict(message=label[:256],label_truncated=len(label)>256,severity=severity,
                               activated=start,cleared=b[0]['timestamp'],duration_ms=hi-lo))
            if scoped:
                cycles[-1].update(object_path=key[0],archive_alarm=key[1])
                intervals.setdefault(key[0],[]).append((lo,hi))
            deltas[lo]=deltas.get(lo,0)+1
            deltas[hi]=deltas.get(hi,0)-1
    peak=overlap=union=depth=last=0
    for t in sorted(deltas):
        if depth>0:union+=t-last
        if depth>1:overlap+=t-last
        depth+=deltas[t]
        peak=max(peak,depth)
        last=t
    cycles.sort(key=lambda r:r['cleared'],reverse=True)
    breakdown=dict(object_overlap=object_overlap(intervals)) if scoped else {}
    return dict(window,pages=pages,matched=len(rows),unpaired_rows=issues,**breakdown,
        key='object path, archive alarm, full message, severity and activation timestamp' if scoped else
            'full message, severity and activation timestamp, not equipment identity',
        paired_count=len(cycles),cycles=cycles[:50],cycles_truncated=len(cycles)>50,
        paired_only=dict(peak_concurrent=peak,any_active_ms=union,overlap_ms=overlap,
                         cumulative_ms=sum(r['duration_ms'] for r in cycles)),
        partial=window['possibly_more'] or bool(window.get('unresolved_objects')) or bool(sum(issues.values())-issues['other']))

def alarm_repeats(rows,window,pages,interval_ms,min_count,scoped=False):
    from collections import defaultdict
    groups=defaultdict(list)
    ignored=0
    for row in rows:
        if row['event']=='other' or not row['message'].strip():
            ignored+=1
            continue
        path=row.get('object_path') if scoped else None
        if scoped and path is None:
            ignored+=1
            continue
        groups[row['message'],row['severity'],path].append(row)
    results=[]
    for (label,severity,path),items in groups.items():
        activations=defaultdict(list)
        clears=defaultdict(list)
        for r in items:
            if r['event']=='activated':activations[r['event_ms']].append(r)
            else:clears[r['active_since']].append(r)
        times=sorted(activations)
        left=peak=ambiguous=gaps=0
        first=last=shortest=None
        for i,t in enumerate(times):
            while t-times[left]>interval_ms:left+=1
            if i-left+1>peak:
                peak=i-left+1
                first=times[left]
                last=t
            bucket=activations[t]
            if len(bucket)!=1 or bucket[0]['active_since'] not in (None,bucket[0]['timestamp']):ambiguous+=1
            if not i:continue
            previous=activations[times[i-1]]
            end=clears.get(previous[0]['timestamp'],[])
            if len(previous)!=1 or len(bucket)!=1 or len(end)!=1:continue
            if any(x['active_since'] not in (None,x['timestamp']) for x in (previous[0],bucket[0])):continue
            if end[0]['duration_ms'] is None or not times[i-1]<=end[0]['event_ms']<=t:continue
            if scoped and (end[0]['archive_alarm'] is None or end[0]['archive_alarm']!=previous[0]['archive_alarm']):continue
            gap=t-end[0]['event_ms']
            gaps+=1
            shortest=gap if shortest is None else min(shortest,gap)
        results.append(dict(message=label[:256],label_truncated=len(label)>256,severity=severity,
            distinct_activation_times=len(times),ambiguous_times=ambiguous,peak_in_interval=peak,
            peak_first_ms=first,peak_last_ms=last,threshold_reached=peak>=min_count,
            observed_reactivation_gaps=gaps,shortest_clear_to_next_ms=shortest))
        if scoped:results[-1]['object_path']=path
    results.sort(key=lambda x:(-x['peak_in_interval'],-x['severity'],x['message']))
    hits=sum(x['threshold_reached'] for x in results)
    return dict(window,pages=pages,interval_ms=interval_ms,min_count=min_count,groups=results[:50],
                ignored_rows=ignored,groups_truncated=len(results)>50,group_count=len(results),
                groups_over_threshold=hits,assessment='observed' if hits else 'incomplete' if window['possibly_more'] or window.get('unresolved_objects') else 'not_observed',
                scope='Distinct activation times by parent path, label and severity. Gaps require a matching archive alarm number on the clear.' if scoped else
                'Observed distinct activation timestamps in a closed rolling window by full message and severity. Matching labels do not identify devices. Gaps only use unique matched clears.')

def journal_csv(rows,header,localized,scoped=False):
    import csv,io,unicodedata
    buf=io.StringIO(newline='')
    writer=csv.writer(buf,delimiter=';' if localized else ',',quoting=csv.QUOTE_ALL,lineterminator='\r\n')
    fields=('timestamp','event_ms','event','update_type','severity','message','message_truncated',
            'archived_active','acknowledged','active_since','duration_ms')
    if scoped:fields+=('object_path','archive_alarm')
    if header:writer.writerow(fields)
    for row in rows:
        values=dict(row)
        for key in ('message','object_path'):
            if values.get(key) is None:continue
            msg=''.join(c if c.isprintable() else ' ' for c in values[key])
            if unicodedata.normalize('NFKC',msg).lstrip().startswith(('=','+','-','@')):msg="'"+msg
            values[key]=msg
        writer.writerow(int(values[k]) if type(values[k])==bool else values[k] for k in fields)
    return buf.getvalue()

def alarm_journal(seconds=60,contains='',min_severity=0,max_severity=65535,event='any',
                  acknowledged=None,limit=50,cursor=None,output='rows',end_ms=None,by_object=False,object_path=None):
    scoped=object_filter(by_object,object_path)
    require(1<=seconds<=3600 and 1<=limit<=100 and 0<=min_severity<=max_severity<=65535,'invalid journal limits')
    require(len(contains)<=128 and contains.isprintable() and contains==contains.strip(),'invalid journal text')
    require(output in ('rows','csv','csv_ru') and event in ('any','activated','cleared','other'),'invalid journal options')
    p=profile()
    spec=('journal',seconds,contains,min_severity,max_severity,event,acknowledged,limit,output,end_ms,by_object,object_path,p)
    needle=contains.casefold()
    def query(args):
        end=archive_end(end_ms,int(datetime.now(timezone.utc).timestamp()*1000),seconds)
        raw=event_window(args,end-seconds*1000,end,100,min_severity,8,False,'local UTC',journal=True,scoped=scoped,object_path=object_path)
        rows=[]
        for row in raw.pop('records'):
            if row['severity']>max_severity or (event!='any' and row['event']!=event):continue
            if acknowledged is not None and row['acknowledged'] is not acknowledged:continue
            if needle not in row['message'].casefold():continue
            rows.append(dict(row,message=row['message'][:512],message_truncated=len(row['message'])>512))
        return dict(window=dict(raw,start_ms=end-seconds*1000,end_ms=end),samples=rows,session=state(p))
    data=snapshot_page(p,spec,limit,cursor,lambda:observe(p,None,query))
    if 'samples' in data:
        rows=data.pop('samples')
        data.update(page_rows=len(rows),output=output)
        if output=='rows':data['rows']=rows
        else:
            header=data['offset']==0
            data.update(header=header,csv=journal_csv(rows,header,output=='csv_ru',scoped))
    return data

def event_window(args,lo,now,limit,min_severity,pages,summary,clock,*,cycles=False,repeats=None,journal=False,scoped=False,object_path=None):
    fields=[dict(name=n,type=t) for n,t in [('Active','BOOL'),('Message','STRING'),('Severity','INT'),
            ('Time','DATE_AND_TIME'),('ActiveTime','DATE_AND_TIME'),('Acked','BOOL'),('UpdateType','STRING')]]
    if scoped:fields.extend([dict(name='EventFullObjectName',type='STRING'),dict(name='AlarmId',type='STRING')])
    unresolved=0
    options=dict(fields=fields,filter='',taskId=0,path='',startTime=lo,endTime=now+1,
                 inverse=True,maxRecs=limit,maxSize=262144)
    rows=[]
    seen=set()
    for number in range(1,pages+1):
        data=post('GetArchivedEvents',**args,**options)
        batch=data.get('recs',[])
        valid(type(batch)==list and type(data.get('hasMore',False))==bool)
        rows.extend(batch[:limit])
        more=len(batch)>limit or data.get('hasMore',False)
        if not more or number==pages or len(batch)>limit:break
        key=data.get('continuationPoint')
        valid(bool(batch) and type(key)==str and 0<len(key)<=1024 and key.isprintable() and key not in seen)
        seen.add(key)
        options['continuationPoint']=key
    result=[]
    for row in rows:
        valid(type(row)==list and len(row)==len(fields))
        active,msg,severity,ts,start,acked,op=row[:7]
        valid((type(active)==bool or active is None) and (type(acked)==bool or acked is None))
        valid(type(msg)==str and type(severity)==int and type(ts)==int and lo<=ts<=now and type(op)==int)
        if severity<min_severity:continue
        if scoped:
            path,alarm=row[7:]
            path=parent_path(path)
            if path is None:unresolved+=1
            if object_path is not None and object_path!=path:continue
            if type(alarm)!=int or not 0<alarm<2**63:alarm=None
        duration=ts-start if op==2 and type(start)==int and 0<start<=ts else None
        result.append(dict(archived_active=active,message=msg if journal or cycles or summary or repeats is not None else msg[:256],severity=severity,
            timestamp=instant(ts),event_ms=ts,active_since=instant(start) if start else None,acknowledged=acked,
            event={1:'activated',2:'cleared'}.get(op,'other'),update_type=op,duration_ms=duration))
        if scoped:result[-1].update(object_path=path,archive_alarm=alarm)
    result.sort(key=lambda item:item['timestamp'],reverse=True)
    window=dict(start=instant(lo),end=instant(now),clock=clock,examined=len(rows),possibly_more=more)
    if scoped:window.update(unresolved_objects=unresolved,object_filter=object_path)
    if repeats is not None:return alarm_repeats(result,window,number,*repeats,scoped=scoped)
    if cycles:return alarm_cycles(result,window,number,scoped)
    if not summary:return dict(window,records=result)
    groups={}
    for event in result:
        key=event['message'],event['severity'],event.get('object_path')
        if scoped and key[2] is None:continue
        bucket=groups.setdefault(key,dict(message=key[0][:256],label_truncated=len(key[0])>256,severity=key[1],activated=0,cleared=0,other=0,
            latest=event['timestamp'],timed_clears=0,longest_ms=None))
        if scoped:bucket['object_path']=key[2]
        bucket[event['event']]+=1
        duration=event['duration_ms']
        if duration is not None:
            bucket['timed_clears']+=1
            bucket['longest_ms']=max(duration,bucket['longest_ms'] or 0)
    ranked=sorted(groups.values(),key=lambda g:(-g['activated'],-g['severity'],g['message']))
    return dict(window,pages=number,matched=sum(bool(r.get('object_path')) or not scoped for r in result),
                group_count=len(groups),groups=ranked[:50],groups_truncated=len(groups)>50,
                group_by='object path, full message and severity' if scoped else 'full message and severity')

def neighbors(points,time_ms,radius_ms):
    from bisect import bisect_left,bisect_right
    def stamp(x):return x['source_ms']
    left=bisect_left(points,time_ms,key=stamp)
    right=bisect_right(points,time_ms,key=stamp)
    def sample(i):
        if i<0 or i>=len(points):return None
        row=points[i]
        when=stamp(row)
        if abs(when-time_ms)>radius_ms:return None
        count=bisect_right(points,when,key=stamp)-bisect_left(points,when,key=stamp)
        if count>1:return dict(offset_ms=when-time_ms,duplicates=count,usable=False)
        return dict(offset_ms=when-time_ms,value=row['value'],quality=row['quality'],quality_code=row['quality_code'],
                    usable=row['quality']=='good' and row['value'] is not None)
    return dict(before=sample(left-1),exact=sample(left) if right>left else None,after=sample(right))

def event_context(tags,seconds,radius_ms,min_severity,limit,end_ms=None,object_path=None):
    scoped=object_filter(False,object_path)
    p=profile()
    require(1<=len(tags)<=4 and len(set(tags))==len(tags) and all(t in p['tags'] for t in tags),'select 1..4 allowed aliases')
    require(1<=seconds<=300 and 1<=radius_ms<=30000 and 0<=min_severity<=65535 and 1<=limit<=24,'invalid event context')
    def query(args):
        now,info=archive_index(p,tags,args)
        end=archive_end(end_ms,now,seconds)
        start=end-seconds*1000
        events=event_window(args,start,end,100,min_severity,4,False,'server UTC',scoped=scoped,object_path=object_path)
        selected=events.pop('records')
        events.update(matched=len(selected),events_truncated=len(selected)>limit,records=selected[:limit],
            radius_ms=radius_ms,tags={},scope='Within interval only. Nearest stored samples. No interpolation or causality.')
        events.update(start_ms=start,end_ms=end)
        for event in events['records']:
            ms=event['event_ms']
            event['window_clipped']=ms-radius_ms<start or ms+radius_ms>end
            span=(radius_ms*2+999)//1000
            stop=min(end,max(ms+radius_ms,start+span*1000))
            if not event['window_clipped']:
                event['review_window']=dict(seconds=span,end_ms=stop)
        for tag,(record,meta) in info.items():
            points=[]
            if record['state']=='indexed' and events['records']:
                lo=max(start,record['first_ms'],events['records'][-1]['event_ms']-radius_ms)
                hi=min(end,record['last_ms'],events['records'][0]['event_ms']+radius_ms)
                if lo<=hi:points,_=raw_points(args,meta,record['type'],lo,hi,True)
            events['tags'][tag]=dict(record,examined=len(points))
            for event in events['records']:
                ms=event['event_ms']
                event.setdefault('signals',{})[tag]=neighbors(points,ms,radius_ms)
        return events
    return observe(p,None,query)

def joint_states(series,start,end,max_gap):
    from collections import Counter
    tags=list(series)
    edges={start,end}
    changes={}
    for name,points in series.items():
        times=Counter(r['source_ms'] for r in points)
        valid(all(start<=t<=end for t in times))
        edges.update(times)
        # Values only hold between two good, unique, close samples. Reset at every other edge.
        events={t:None for t in times}
        for left,right in zip(points,points[1:]):
            a,b=left['source_ms'],right['source_ms']
            valid(a<=b)
            if times[a]==times[b]==1 and b-a<=max_gap and all(
                    r['quality']=='good' and type(r['value']) is bool for r in (left,right)):
                events[a]=left['value']
        changes[name]=events
    current={t:None for t in tags}
    durations=Counter()
    runs=Counter()
    longest=Counter()
    missing=Counter()
    count=[0]*(len(tags)+1)
    last=None
    run=0
    unknown=0
    axis=sorted(edges)
    for a,b in zip(axis,axis[1:]):
        for name in tags:
            if a in changes[name]:current[name]=changes[name][a]
        dt=b-a
        absent=[k for k,v in current.items() if v is None]
        if absent:
            unknown+=dt
            for name in absent:missing[name]+=dt
            last=None
            continue
        state=tuple(t for t in tags if current[t])
        if state!=last:
            runs[state]+=1
            run=0
        run+=dt
        last=state
        longest[state]=max(longest[state],run)
        durations[state]+=dt
        count[len(state)]+=dt
    covered=sum(count)
    valid(covered+unknown==end-start and covered==sum(durations.values()))
    states=[dict(active=list(k),duration_ms=durations[k],segments=runs[k],longest_ms=longest[k])
            for k in sorted(durations,key=lambda x:(len(x),x))]
    return dict(states=states,covered_ms=covered,unknown_ms=unknown,complete=not unknown,
                missing_ms={tag:missing[tag] for tag in tags},by_active_count_ms=count if covered else None,
                all_off_ms=count[0] if covered else None,simultaneous_ms=sum(count[2:]) if covered else None,
                all_on_ms=count[-1] if covered else None)

def state_summary(tags,seconds,max_gap_ms,end_ms):
    require(2<=len(tags)<=6 and len(set(tags))==len(tags),'select 2..6 distinct BOOL aliases')
    require(1<=seconds<=300 and 1<=max_gap_ms<=300000,'invalid interval or gap')
    p=profile()
    require(all(t in p['tags'] and p['tags'][t][1]=='BOOL' for t in tags),'select approved BOOL aliases')
    def query(args):
        now,info=archive_index(p,tags,args)
        end=archive_end(end_ms,now,seconds)
        start=end-seconds*1000
        series={}
        metadata={}
        for tag in tags:
            row,meta=info[tag]
            points=[]
            if row['state']=='indexed':
                lo,hi=max(start,row['first_ms']),min(end,row['last_ms'])
                if lo<=hi:points,_=raw_points(args,meta,'BOOL',lo,hi,True)
            series[tag]=points
            metadata[tag]=dict(state=row['state'],records=len(points),**sample_evidence(points))
        return dict(start_ms=start,end_ms=end,start_utc=instant(start),end_utc=instant(end),
                    max_gap_ms=max_gap_ms,tags=metadata,**joint_states(series,start,end,max_gap_ms),
                    scope='Common covered time only. BOOL left hold. Segments are observed spans, not start counts. Missing times may overlap.')
    return observe(p,None,query)

def period_totals(points,typ,start,end,max_gap,rate):
    from collections import Counter
    from math import fsum
    stamps=Counter(x['source_ms'] for x in points)
    unknown=dict(edges=end-start,duplicates=0,invalid=0,gaps=0)
    if points:unknown['edges']-=points[-1]['source_ms']-points[0]['source_ms']
    good_ms=on_ms=rises=falls=0
    terms=[]
    for left,right in zip(points,points[1:]):
        a,b=left['source_ms'],right['source_ms']
        valid(start<=a<=b<=end)
        dt=b-a
        if not dt:continue
        if stamps[a]>1 or stamps[b]>1:unknown['duplicates']+=dt
        elif any(x['quality']!='good' or x['value'] is None for x in (left,right)):unknown['invalid']+=dt
        elif dt>max_gap:unknown['gaps']+=dt
        else:
            good_ms+=dt
            v,w=left['value'],right['value']
            if typ=='BOOL':
                if v:on_ms+=dt
                rises+=int(not v and w)
                falls+=int(v and not w)
            else:terms.append((v/2+w/2)*dt)
    valid(sum(unknown.values())+good_ms==end-start)
    data=dict(records=len(points),covered_ms=good_ms,uncovered_ms=end-start-good_ms,excluded_ms=unknown,
              coverage=good_ms/(end-start),complete=good_ms==end-start)
    if typ=='BOOL':
        data.update(on_ms=on_ms if good_ms else None,off_ms=good_ms-on_ms if good_ms else None,
                    rising_edges=rises,falling_edges=falls)
    else:
        total=fsum(terms)
        valid(isfinite(total))
        data.update(time_mean=total/good_ms if good_ms else None)
        if rate:data['integral_per_hour_input']=total/3600000 if good_ms else None
    return data

def archive_totals(tags,seconds,max_gap_ms,rates_per_hour,end_ms=None):
    p=profile()
    require(1<=len(tags)<=6 and len(set(tags))==len(tags) and all(t in p['tags'] for t in tags),'select 1..6 allowed aliases')
    require(len(set(rates_per_hour))==len(rates_per_hour) and
            all(t in tags and p['tags'][t][1]!='BOOL' for t in rates_per_hour),'select unique numeric rate aliases')
    require(1<=seconds<=300 and 1<=max_gap_ms<=300000,'invalid interval or gap')
    def query(args):
        now,info=archive_index(p,tags,args)
        end=archive_end(end_ms,now,seconds)
        start=end-seconds*1000
        totals={}
        for tag,(record,meta) in info.items():
            points=[]
            if record['state']=='indexed' and record['last_ms']>=start and record['first_ms']<=end:
                points,_=raw_points(args,meta,record['type'],max(start,record['first_ms']),end,True)
            totals[tag]=dict(record,**sample_evidence(points),**period_totals(points,record['type'],start,end,max_gap_ms,tag in rates_per_hour))
        return dict(start_ms=start,end_ms=end,start_utc=instant(start),end_utc=instant(end),max_gap_ms=max_gap_ms,tags=totals,
            scope='Covered intervals only. Numeric trapezoids, BOOL left hold. Rate aliases assume units per hour.')
    return observe(p,None,query)

def interval_cells(points,typ,start,end,width,max_gap,rate):
    from collections import Counter
    from math import fsum
    stamps=Counter(x['source_ms'] for x in points)
    count=(end-start+width-1)//width
    def index(t):return min(count-1,(t-start)//width)
    good=[[] for _ in range(count)]
    invalid=[0]*count
    areas=[[] for _ in range(count)]
    coverage=[0]*count
    active=[0]*count
    rises=[0]*count
    edges=[0]*count
    def accepted(x):
        return stamps[x['source_ms']]==1 and x['quality']=='good' and x['value'] is not None
    for x in points:
        t=x['source_ms']
        valid(start<=t<=end)
        if accepted(x):good[index(t)].append(x['value'])
        else:invalid[index(t)]+=1
    for left,right in zip(points,points[1:]):
        a,b=left['source_ms'],right['source_ms']
        valid(a<=b)
        if not accepted(left) or not accepted(right) or not 0<b-a<=max_gap:continue
        x,y=left['value'],right['value']
        if typ=='BOOL':
            edges[index(b)]+=1
            rises[index(b)]+=int(not x and y)
        for i in range(index(a),index(b-1)+1):
            lo=max(a,start+i*width)
            hi=min(b,start+(i+1)*width)
            dt=hi-lo
            coverage[i]+=dt
            if typ=='BOOL':
                if x:active[i]+=dt
            else:
                # The trapezoid clipped to this bucket has the value at its midpoint as its mean.
                alpha=((lo-a)+(hi-a))/(2*(b-a))
                areas[i].append(((1-alpha)*x+alpha*y)*dt)
    cells=[]
    for i,values in enumerate(good):
        duration=min(width,end-start-i*width)
        ms=coverage[i]
        valid(0<=ms<=duration)
        cell=dict(count=len(values),excluded=invalid[i],first=values[0] if values else None,
                  last=values[-1] if values else None,covered_ms=ms,uncovered_ms=duration-ms,complete=ms==duration)
        if typ=='BOOL':
            cell.update(on_ms=active[i] if ms else None,rising_edges=rises[i] if edges[i] else None,
                        observed_pairs=edges[i])
        else:
            total=fsum(values) if values else None
            area=fsum(areas[i])
            valid(isfinite(area) and (total is None or isfinite(total)))
            cell.update(minimum=min(values,default=None),maximum=max(values,default=None),sum=total,
                        mean=total/len(values) if values else None,time_mean=area/ms if ms else None)
            if rate:cell['integral_per_hour_input']=area/3600000 if ms else None
        cells.append(cell)
    return cells

def period_preview(tags,seconds,interval_ms,max_gap_ms,rates_per_hour,end_ms=None):
    p=profile()
    require(1<=len(tags)<=6 and len(set(tags))==len(tags) and all(t in p['tags'] for t in tags),'select 1..6 allowed aliases')
    require(len(set(rates_per_hour))==len(rates_per_hour) and
            all(t in tags and p['tags'][t][1]!='BOOL' for t in rates_per_hour),'select unique numeric rate aliases')
    require(1<=seconds<=300 and 1<=max_gap_ms<=300000 and 1<=interval_ms<=seconds*1000,'invalid report interval or gap')
    count=(seconds*1000+interval_ms-1)//interval_ms
    require(count<=60 and count*len(tags)<=120,'limit preview to 60 rows and 120 cells')
    def query(args):
        now,info=archive_index(p,tags,args)
        end=archive_end(end_ms,now,seconds)
        start=end-seconds*1000
        rows=[dict(start_ms=i,end_ms=min(i+interval_ms,end),cells={}) for i in range(start,end,interval_ms)]
        metadata={}
        for tag,(record,meta) in info.items():
            points=[]
            if record['state']=='indexed':
                lo,hi=max(start,record['first_ms']),min(end,record['last_ms'])
                if lo<=hi:points,_=raw_points(args,meta,record['type'],lo,hi,True)
            metadata[tag]=dict(state=record['state'],type=record['type'],records=len(points),
                               totals=period_totals(points,record['type'],start,end,max_gap_ms,tag in rates_per_hour),
                               **sample_evidence(points))
            data=interval_cells(points,record['type'],start,end,interval_ms,max_gap_ms,tag in rates_per_hour)
            for r,c in zip(rows,data,strict=True):r['cells'][tag]=c
        return dict(start_ms=start,end_ms=end,start_utc=instant(start),end_utc=instant(end),interval_ms=interval_ms,max_gap_ms=max_gap_ms,
                    rows=rows,tags=metadata,scope='Preview only. Left-closed buckets, final end included. Exact good samples for statistics. Time estimates use covered spans only. BOOL edges assigned at the later sample.')
    return observe(p,None,query)

def align_samples(live,archived):
    """Do not infer a match from nearby times, absent quality or equal sample counts."""
    from collections import Counter,defaultdict
    index=defaultdict(list)
    counts=Counter()
    for value in archived:index[value['source_ms']].append(value)
    repeated=Counter(x['source_ms'] for x in live)
    examples=[]
    for sample in live:
        t=sample['source_ms']
        records=index.get(t,[])
        record=records[0] if len(records)==1 else None
        if t is None:state='no_timestamp'
        elif repeated[t]>1 or len(records)>1:state='ambiguous'
        elif not records:state='no_exact_record'
        elif sample['value'] is None or record['value'] is None:state='null_value'
        elif 'nonzero' in (sample['quality'],record['quality']):state='nonzero_quality'
        else:
            state='equal' if sample['value']==record['value'] else 'different'
            if 'unknown' in (sample['quality'],record['quality']):state+='_quality_unknown'
        counts[state]+=1
        if record is not None and repeated[t]==1 and t is not None:
            examples.append(dict(source_utc=sample['source_utc'],state=state,live=sample['value'],
                archived=record['value'],live_quality=sample['quality_code'],archive_quality=record['quality_code']))
    examples.sort(key=lambda x:not x['state'].startswith('different'))
    return dict(live_samples=len(live),archive_samples=len(archived),counts=dict(counts),exact_pairs=len(examples),
                examples=examples[:8],examples_truncated=len(examples)>8)

def compare_archive(p,tags,live,args,now):
    end,info=archive_index(p,tags,args)
    if now is not None and end<now:raise Fault('clock_skew')
    start=end-30000
    out={}
    for tag,(record,meta) in info.items():
        entry=live[tag]
        points=[]
        if record['state']=='indexed' and record['first_ms']<=end and record['last_ms']>=start:
            points,_=raw_points(args,meta,record['type'],max(start,record['first_ms']),end,True)
        out[tag]=dict(monitor=entry['state'],archive=record['state'],
                      **align_samples(entry['samples'],points))
    return dict(start_utc=instant(start),end_utc=instant(end),tags=out,
                scope='Up to 128 latest live samples, 30 s archive, exact source timestamps only. Missing pairs may reflect archive settings or delay.')

def archive_compare(tags,seconds):
    require(1<=seconds<=5 and 1<=len(tags)<=4,'select 1..4 tags for 1..5 seconds')
    return _collect(tags,1,2000,seconds,compare=True)

def excursions(points,direction,threshold,reset,max_gap_ms,min_span_ms):
    """Split at uncertain data. A span covers first to last observed active point only."""
    from collections import Counter
    stamps=Counter(x['source_ms'] for x in points)
    current=None
    periods=[]
    state='unknown'
    previous=None
    rejected=gaps=0
    def close(reason,end=None):
        nonlocal current,state
        if current is not None:
            current.update(end_reason=reason,clear_ms=end,observed_span_ms=current['last_ms']-current['first_ms'])
            periods.append(current)
            current=None
        state='unknown'
    high=direction=='high'
    for row in points:
        t,v=row['source_ms'],row['value']
        if previous is not None and t-previous>max_gap_ms:
            close('gap')
            gaps+=1
        if stamps[t]>1 or row['quality']!='good' or v is None:
            close('duplicate_time' if stamps[t]>1 else 'invalid_sample')
            rejected+=1
            previous=None
            continue
        previous=t
        reached=v>=threshold if high else v<=threshold
        cleared=v<=reset if high else v>=reset
        if cleared:
            close('reset',t)
            state='normal'
        elif current is not None:
            current.update(last_ms=t,extreme=(max if high else min)(current['extreme'],v),samples=current['samples']+1)
        elif reached:
            current=dict(first_ms=t,last_ms=t,extreme=v,samples=1,start_uncertain=state=='unknown')
            state='active'
    final=state
    close('window_end')
    matches=[x for x in periods if x['observed_span_ms']>=min_span_ms]
    return dict(direction=direction,threshold=threshold,reset=reset,min_span_ms=min_span_ms,max_gap_ms=max_gap_ms,
                rejected_samples=rejected,gaps=gaps,total=len(periods),matched=len(matches),last_sample_state=final,
                longest_observed_ms=max((x['observed_span_ms'] for x in periods),default=None),
                periods=matches[-50:],truncated=len(matches)>50,
                scope='Historical samples only. No interpolation, no active alarm or equipment state inferred.')

def threshold_review(tag,direction,threshold,reset,seconds,max_gap_ms,min_span_ms):
    p=profile()
    require(tag in p['tags'] and p['tags'][tag][1]!='BOOL','select an allowed numeric alias')
    require(all(type(x) in (int,float) and -1e100<=x<=1e100 for x in (threshold,reset)) and
            ((direction=='high' and reset<threshold) or (direction=='low' and reset>threshold)),'invalid hysteresis')
    require(1<=seconds<=300 and 1<=max_gap_ms<=300000 and 0<=min_span_ms<=seconds*1000,'invalid time bounds')
    data=history(tag,seconds,paged=True)
    if data['connection']!='connected':return data
    data.pop('session')
    rows=data.pop('samples')
    return dict(data,records=len(rows),**excursions(rows,direction,threshold,reset,max_gap_ms,min_span_ms))

def parse_tasks(data):
    from math import isfinite
    rows=data['tasks']
    server=data['serverTime']
    instant(server)
    valid(type(rows)==list and len(rows)<=128)
    out={}
    fields={'period':'period_ms','avgPeriod':'mean_period_ms','minPeriod':'min_period_ms','maxPeriod':'max_period_ms',
        'lastCycle':'last_work_ms','avgWorkTime':'mean_work_ms','minWorkTime':'min_work_ms','maxWorkTime':'max_work_ms',
        'memory':'memory_bytes','errors':'errors','allTime':'total_work_ms','count':'cycles'}
    for row in rows:
        identifier,code=row['taskId'],row['code']
        valid(type(identifier)==int and 0<=identifier<2**63 and identifier not in out and
              type(code) in (int,float) and 0<=code<2**32 and int(code)==code)
        task=out[identifier]=dict(task_id=identifier,code=int(code))
        if code:continue
        for source,key in fields.items():
            value=row.get(source)
            valid(value is None or type(value) in (int,float) and isfinite(value) and value>=0)
            if key in ('cycles','errors') and value is not None:
                valid(value==int(value) and value<2**53)
                value=int(value)
            task[key]=value
        period=task['period_ms']
        peak=task['max_work_ms']
        task['peak_above_period']=peak>period if period and peak is not None else None
    return server,out

def task_window(start,finish):
    t0,first=start
    t1,last=finish
    valid(t1>t0)
    result=[]
    for key in sorted(set(first)|set(last)):
        a,b=first.get(key),last.get(key)
        row=dict(b or dict(task_id=key),cycle_delta=None,error_delta=None)
        if not a:state='appeared'
        elif not b:state='missing'
        elif a['code'] or b['code']:state='unavailable'
        elif any(x['cycles'] is None for x in (a,b)):state='unknown'
        elif any(a[k] is not None and b[k] is not None and a[k]>b[k] for k in ('cycles','errors','total_work_ms')):
            state='counter_reset'
        else:
            row['cycle_delta']=b['cycles']-a['cycles']
            if a['errors'] is not None and b['errors'] is not None:row['error_delta']=b['errors']-a['errors']
            state='advancing' if row['cycle_delta'] else 'unchanged'
        result.append(dict(row,observation=state))
    return dict(start_utc=instant(t0),end_utc=instant(t1),observed_ms=t1-t0,tasks=result,
        scope='Local Runtime task statistics. Peaks may precede this window. An unchanged counter does not establish a fault.')

def task_statistics(seconds):
    p=profile()
    require(1<=seconds<=5,'select 1..5 seconds')
    def query(args):
        def collect():return parse_tasks(post('GetTaskStatistics',**args,getAll=True))
        start=collect()
        sleep(seconds)
        return task_window(start,collect())
    return observe(p,None,query)

class ScaleExpectation(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True,allow_inf_nan=False)
    id:StrictInt=Field(gt=0,lt=2**63)
    type:str=Field(pattern='^(REAL|LREAL)$')
    thresholds:dict[str,StrictInt|StrictFloat]=Field(min_length=1,max_length=4)
    active_fields:list[str]=Field(max_length=4)

def review_scale(expected,observed,tolerance):
    thresholds=expected.thresholds
    enabled={'Active'+k for k in expected.active_fields}
    fields=observed['scale']
    result=[]
    for k in sorted(set(thresholds)|enabled|set(fields)):
        rec=fields.get(k)
        setpoint=thresholds.get(k)
        actual=rec['value'] if rec else None
        if rec is None:state='unobserved'
        elif k not in thresholds and k not in enabled:state='unexpected_field'
        elif rec['quality']=='nonzero' or actual is None or rec['status_encoding']=='unknown':state='invalid_quality_or_value'
        elif k in enabled:state='flag_reported'
        else:state='match' if abs(actual-setpoint)<=tolerance else 'different'
        result.append(dict(field=k,expected_value=setpoint,observed_value=actual,state=state,
                           status_encoding=rec['status_encoding'] if rec else None))
    codes={x['state'] for x in result}
    outcome=('different' if codes & {'unexpected_field','different'} else
             'incomplete' if codes & {'unobserved','invalid_quality_or_value'} else 'match')
    return dict(outcome=outcome,monitor=observed['state'],fields=result)

def scale_check(expected,seconds,tolerance):
    p=profile()
    require(1<=len(expected)<=4 and 0<=tolerance<=1e12,'select 1..4 profiles and a finite absolute tolerance')
    for tag,entry in expected.items():
        require(p['tags'].get(tag)==[entry.id,entry.type],'alias, signal ID or type mismatch')
        require(set(entry.thresholds)<={'Hi','HiHi','Lo','LoLo'} and
                len(set(entry.active_fields))==len(entry.active_fields) and set(entry.active_fields)<=set(entry.thresholds)
                and all(-1e100<=v<=1e100 for v in entry.thresholds.values()),'invalid threshold fields')
    response=scale_read(list(expected),seconds)
    if response['connection']!='connected':return response
    tags={k:review_scale(entry,response['tags'][k],tolerance) for k,entry in expected.items()}
    return dict(identity(p),server_utc=response['server_utc'],tags=tags,tolerance=tolerance,
                passed=all(row['outcome']=='match' for row in tags.values()),
                scope='Last observed limits and flag presence only. No proof of project equivalence or source freshness.')
