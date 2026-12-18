"""Local recurring reports only. No OS task registration, network, commands or arbitrary output paths."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
from threading import Thread,Event
import json,os,re,uuid
from pydantic import Field,StrictInt,StrictBool
from typing import Literal
if __package__:from . import matrix as m
else:import matrix as m
p,store,check=m.p,m.store,m.check

class Job(p.Strict):
    archive:str
    form:m.Form
    format:Literal['xlsx','pdf','both']='both'
    delay_minutes:StrictInt=Field(default=5,ge=0,le=1440)
    allow_partial:StrictBool=False

def location(key):
    check(bool(re.fullmatch('[a-f0-9]{64}',key)),'invalid schedule ID')
    return store.lab/'schedules'/(key+'.json')

def read(key):
    file=store.local(location(key))
    check(file.stat().st_size<=1024**2,'invalid schedule size')
    state=json.loads(file.read_bytes(),object_pairs_hook=store.unique_fields,parse_constant=store.reject_constant)
    check(state['id']==key==m.signature(state['job']),'schedule identity changed')
    return state

def commit(state):
    file=location(state['id'])
    file.parent.mkdir(exist_ok=True)
    store.local(file.parent,directory=True)
    if os.path.lexists(file):store.local(file)
    tmp=file.parent/(uuid.uuid4().hex+'.tmp')
    store.write_new(tmp,json.dumps(state,allow_nan=False,ensure_ascii=False))
    os.replace(tmp,file)

def keys():
    folder=store.lab/'schedules'
    if not folder.exists():return []
    return sorted(f.stem for f in store.local(folder,directory=True).glob('*.json') if re.fullmatch('[a-f0-9]{64}',f.stem))

def advance(period):
    _,end=p.bounds(period)
    patch={'date':end.date().isoformat()}
    if period.kind=='shift':patch['start']=end.strftime('%H:%M')
    return period.model_copy(update=patch)

def due(period,delay):
    return p.bounds(period)[1]+timedelta(minutes=delay)

def describe(state):
    job=Job.model_validate(state['job'])
    period=p.Period.model_validate(state['cursor'])
    return dict(id=state['id'],name=job.form.table.name,archive=job.archive,enabled=state['enabled'],
        next_period=state['cursor'],due=due(period,job.delay_minutes).isoformat(),
        allow_partial=job.allow_partial,count=state['count'],last=state.get('last'),error=state.get('error'))

def identity(job):
    m.validate(job.form.table)
    def read_ids(db):
        keys=[]
        for row in job.form.table.rows:
            for key in row.ids:
                item=db.execute('select itemid,substr(name,1,160),type from items where id=?',(key,)).fetchone()
                check(item is not None,'missing scheduled channel')
                keys.append(item)
        return dict(channels=keys)
    data=p.archive_read(p.archive_file(job.archive),read_ids)
    return m.signature([data['project_guid'],data['channels']]),data['archive_sha256']

def enable(job,plan_id=None):
    with store.editor_lock():
        identity_id,digest=identity(job)
        key=m.signature(job.model_dump())
        file=location(key)
        if file.exists():
            state=read(key)
            check(state['identity']==identity_id,'archive project or channels changed')
        else:
            check(len(keys())<128,'schedule capacity')
            state=dict(id=key,identity=identity_id,job=job.model_dump(),cursor=job.form.period.model_dump(),
                       enabled=False,count=0)
        dates=[]
        period=p.Period.model_validate(state['cursor'])
        for _ in range(3):
            dates.append(due(period,job.delay_minutes).isoformat())
            period=advance(period)
        token=m.signature([store.VERSION,key,identity_id,digest,state['cursor']])
        if plan_id is not None:
            check(plan_id==token,'schedule or archive changed')
            state['enabled']=True
            state.pop('error',None)
            commit(state)
        return dict(**describe(state),plan_id=token,next_runs=dates,archive_sha256=digest)

def status(key=None):
    with store.editor_lock(attempts=41):
        return dict(schedules=[describe(read(k)) for k in ([key] if key is not None else keys())],
                    worker='local stdio server or report_worker.py')

def disable(key):
    with store.editor_lock(attempts=41):
        state=read(key)
        if state['enabled']:
            state['enabled']=False
            commit(state)
        return describe(state)

def run(key,now=None):
    with store.editor_lock():
        state=read(key)
        job=Job.model_validate(state['job'])
        period=p.Period.model_validate(state['cursor'])
        now=now or datetime.now(timezone.utc)
        if not state['enabled'] or now<due(period,job.delay_minutes):
            return dict(status='disabled' if not state['enabled'] else 'waiting',**describe(state))
        try:
            result=m.pivot(job.archive,job.form.model_copy(update={'period':period}))
            mapping=[(c['parameter'],c['name'],c['type']) for r in result['rows'] for c in r['channels']]
            check(m.signature([result['project_guid'],mapping])==state['identity'],'archive project or channels changed')
            check(job.allow_partial or not result['total']['partial'],'waiting for complete archive coverage')
            receipt=m.render(result,job.format)
            next_period=advance(period)
            state.update(cursor=next_period.model_dump(),last=receipt,count=state['count']+1)
            state.pop('error',None)
            if next_period.date>='2100-01-01':
                state.update(enabled=False,cursor=period.model_dump())
        except Exception as exc:
            message=str(exc)[:180] if isinstance(exc,p.ToolError) else 'Read or export failed'
            if state.get('error')!=message:
                state['error']=message
                commit(state)
            return dict(status='blocked',**describe(state))
        commit(state)
        return dict(status='generated',**describe(state))

def cycle():
    for key in keys():
        try:
            state=read(key)
            if state['enabled'] and datetime.now(timezone.utc)>=datetime.fromisoformat(describe(state)['due']):
                run(key)
        except (OSError,ValueError,KeyError,p.ToolError):
            # Another client may be holding the lock. The cursor only advances on success.
            continue

def loop(stop,interval=30):
    while not stop.wait(interval):
        try:cycle()
        except (OSError,p.ToolError):continue

def serve(server):
    # An empty lab has no active jobs. The thread cannot outlive this stdio process.
    stop=Event()
    thread=Thread(target=loop,args=(stop,10),name='local-report-clock',daemon=True)
    thread.start()
    try:server.run()
    finally:
        stop.set()
        thread.join(timeout=185)
