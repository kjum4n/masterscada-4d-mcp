"""Read-only JSON diagnostics for one explicitly pinned local imitation Runtime."""
from datetime import datetime,timezone
from contextlib import contextmanager
from http.client import HTTPConnection,HTTPException
from threading import Lock
from math import isfinite
from time import monotonic,sleep
import json,os,re
from mcp.server.mcpserver.exceptions import ToolError
if __package__:from . import demo_store as store
else:import demo_store as store

URL='http://127.0.0.1:8045'
TYPES={'INT','DINT','REAL','LREAL','BOOL'}
METHODS=frozenset('GetState|Login|Logout|CreateDataSubscription|DeleteDataSubscription|CreateMonitoredDataItems|PublishData|HistoryReadRaw|CreateEventSubscription|DeleteEventSubscription|CreateMonitoredEvents|PublishEvents|GetArchiveItems|RefreshEvents'.split('|'))
lock=Lock()

def require(ok,why):
    if not ok:raise ToolError('Runtime: '+why)

def profile():
    raw=os.getenv('MS4D_DIAGNOSTIC_PROFILE','')
    require(os.getenv('MS4D_TRUSTED_TEST_HOST')=='1' and 0<len(raw)<=8192,'diagnostics disabled')
    try:
        p=json.loads(raw,object_pairs_hook=store.unique_fields,parse_constant=store.reject_constant)
        assert_keys={'url','project_id','version','tags'}
        require(type(p)==dict and set(p)==assert_keys and p['url']==URL and p['project_id']==store.DEMO_GUID,'unapproved fixture')
        require(type(p['version'])==str and re.fullmatch('[0-9]{1,12}',p['version']),'version required')
        tags=p['tags']
        require(type(tags)==dict and 1<=len(tags)<=32,'select up to 32 local fixture tags')
        ids=set()
        for name,pair in tags.items():
            require(re.fullmatch('[A-Za-z][A-Za-z0-9_]{0,47}',name) and type(pair)==list and len(pair)==2
                and type(pair[0])==int and 0<pair[0]<2**63 and pair[0] not in ids and type(pair[1])==str
                and pair[1] in TYPES,'invalid tag allowlist')
            ids.add(pair[0])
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

def post(method,**args):
    if method not in METHODS:raise Fault('method_refused')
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
            if method in ('HistoryReadRaw','GetArchiveItems'):raise Fault(f"{method}_error_{data['code']}")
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
    p=profile()
    require(1<=len(tags)<=16 and len(set(tags))==len(tags) and all(t in p['tags'] for t in tags),'select unique allowed aliases')
    require(1<=samples<=12 and 1<=stale_ms<=86400000,'invalid samples or stale_ms')
    def query(args):
        items=[dict(itemId=p['tags'][t][0],type=p['tags'][t][1],taskId=0,path='',clientHandle=i+1,
                    timestampsToReturn='Source',queueSize=12,dataSourceId='MPLCDataSource') for i,t in enumerate(tags)]
        res=post('CreateMonitoredDataItems',**args,items=items)['items']
        valid(type(res)==list and len(res)==len(tags))
        codes={r['clientHandle']:r['statusCode'] for r in res}
        valid(set(codes)==set(range(1,len(tags)+1)) and all(type(x)==int for x in codes.values()))
        rows={i:[] for i in codes}
        cursor=0
        end=monotonic()+4
        now=None
        while monotonic()<end and any(not c for c in codes.values()):
            if all(codes[i] or rows[i] for i in codes) and max(map(len,rows.values()))>=samples:break
            packet=post('PublishData',**args,ackSequenceNumber=cursor)
            cursor=packet.get('sequenceNumber',cursor)
            now=packet['serverTime']
            instant(now)
            for r in packet.get('recs',[]):
                i=r['clientHandle']
                valid(type(i)==int and i in rows and codes[i]==0)
                rows[i].append(r)
                rows[i]=rows[i][-samples:]
            sleep(.06)
        result={}
        for i,t in enumerate(tags,1):
            typ=p['tags'][t][1]
            points=[point(r,typ,now,stale_ms) for r in rows[i]]
            result[t]=dict(type=typ,monitored_item_status=codes[i],samples=points,
                state='rejected' if codes[i] else 'observed' if points else 'no_data')
        return dict(server_utc=instant(now) if now else None,tags=result)
    return observe(p,'Data',query)

def alarms():
    p=profile()
    def query(args):
        fields=[dict(name=k,type=t) for k,t in [('Active','BOOL'),('Message','STRING'),('Severity','INT'),
                    ('Time','DATE_AND_TIME'),('AlarmId','STRING'),('EventType','STRING'),('UpdateType','STRING')]]
        res=post('CreateMonitoredEvents',**args,items=[dict(clientHandle=1,taskId=0,path='',fields=fields,filter='')])
        if res['items'][0]['statusCode']!=0:raise Fault('events_unavailable')
        post('RefreshEvents',**args)
        cursor=0
        active={}
        updates=0
        for _ in range(7):
            sleep(.12)
            packet=post('PublishEvents',**args,ackSequenceNumber=cursor)
            cursor=packet.get('sequenceNumber',cursor)
            for rec in packet.get('recs',[]):
                valid(rec['clientHandle']==1)
                row=rec.get('fields')
                if not row:continue
                enabled,msg,priority,ms,alarm,event,change=row
                valid(type(enabled)==bool and type(msg)==str and type(priority)==int)
                key=(alarm,event,msg)
                updates+=1
                if enabled:active[key]=dict(message=msg[:256],severity=priority,time_utc=instant(ms))
                else:active.pop(key,None)
                valid(len(active)<=128)
        return dict(active=list(active.values()),updates=updates,scope='observed during refresh only',
                    pending=bool(packet.get('hasMore')),server_utc=instant(packet['serverTime']))
    return observe(p,'Event',query)

def history(tag,seconds=30,limit=100):
    p=profile()
    require(tag in p['tags'],'select an allowed alias')
    require(1<=seconds<=300 and 1<=limit<=500,'invalid seconds or limit')
    def query(args):
        item,typ=p['tags'][tag]
        res=post('GetArchiveItems',**args,items=[dict(taskId=0,itemId=item,path='',type=typ)])
        if not res.get('items'):raise Fault('archive_unavailable')
        valid(len(res['items'])==1)
        meta=res['items'][0]
        if meta.get('statusCode')!=0 or not meta.get('archiveItemId'):raise Fault('archive_unavailable')
        valid(meta.get('type')==typ)
        end=res['serverTime']
        instant(end)
        start=max(end-seconds*1000,meta.get('startTime') or 0)
        valid(0<start<=end)
        result=post('HistoryReadRaw',**args,parameters=dict(startTime=start,endTime=end,
            returnBounds=False,returnFirstLastValue=False,resampleInterval=0),
            data=[dict(archiveItemId=meta['archiveItemId'],clientHandle=1)])['data']
        valid(type(result)==list and len(result)==1 and result[0]['archiveItemId']==meta['archiveItemId'])
        page=result[0]
        rows=page.get('values',[])
        valid(type(rows)==list)
        points=[]
        for row in rows:
            valid(type(row)==list and len(row)==3)
            ms,value,code=row
            valid(type(ms)==int and start<=ms<=end)
            point_data=point(dict(sourceTime=ms,value=value,statusCode=code),typ,end,seconds*1000)
            del point_data['freshness']
            points.append(point_data)
        points.sort(key=lambda x:x['source_ms'])
        return dict(tag=tag,type=typ,start_utc=instant(start),end_utc=instant(end),
                    samples=points[-limit:],truncated=bool(len(rows)>limit or page.get('areMoreValues') or page.get('continuationPoint')))
    return observe(p,None,query)
