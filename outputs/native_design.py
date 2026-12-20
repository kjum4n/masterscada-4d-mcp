"""Offline SCADA design tools. Only allowlisted editor properties on checked copies."""
from typing import Literal
from pydantic import Field,StrictInt,StrictBool,StrictFloat
from math import isfinite
import json,os,re,ipaddress
if __package__:from . import native_workspace as w
else:import native_workspace as w
n,p,m,store=w.n,w.p,w.m,w.store

def check(ok,message):
    if not ok:raise p.ToolError('Design: '+message)

Kind=Literal['screen','graphic','trend','journal','alarm','limits','archive','storage','channel','pen','driver','module']
class Edit(p.Strict):
    id:w.Id
    kind:Kind
    fields:dict[str,StrictInt|StrictFloat|StrictBool|str]=Field(min_length=1,max_length=20,description='Use only field names and value types listed by native_design_schema.')
class Batch(p.Strict):
    items:list[Edit]=Field(min_length=1,max_length=48)
    allow_library:StrictBool=False
    allow_shared:StrictBool=False
    allow_driver:StrictBool=False
    allow_rebind:StrictBool=False

TYPES={'screen':'View.ViewDeclarationInObject','graphic':'View.ViewUsage','trend':'View.ViewUsage',
       'journal':'View.JournalUsage','alarm':'AlarmUsage','limits':'Struct.Field','archive':'ArchiveTemplate',
       'storage':'System.Archive','channel':'System.Channel','pen':'Var.ArrayField','module':'System.IOModule','driver':'System.Protocol'}
COMMON=dict(width=(1,16384),height=(1,16384),fill='color')
WIDGET=dict(**COMMON,x=(-16384,16384),y=(-16384,16384),border='color',border_width=(0,40))
SCALE=('raw_min','raw_max','scaled_min','scaled_max')
RULES={
 'screen':COMMON,
 'graphic':dict(**WIDGET,text='plain',font_size=(6,144),font_color='color',bold='bool',italic='bool'),
 'trend':dict(**WIDGET,ticks=(2,100),tick_height=(1,60),axis_width=(0.25,10),resample=(0,86400),bad_color='color',scrollbar='bool'),
 'journal':dict(**WIDGET,show_filter='bool',show_legend='bool',show_toolbar='bool',show_status='bool',
                autoscroll='bool',show_list='bool',show_tree='bool',show_scrollbar='bool',show_selection='bool'),
 'alarm':dict(message='plain',severity=(1,10)),
 'limits':{},
 'archive':dict(deadband=(0,1e10),percent='bool',min_ms=(0,86400000),max_ms=(0,86400000),on_change='bool',on_shutdown='bool',all_samples='bool'),
 'storage':dict(autosave='bool',autosave_ms=(1000,86400000)),
 'channel':{**{k:(-1e10,1e10) for k in SCALE},'scaling':'bool','node_id':'node_id','oid':'oid'},
 'pen':dict(min_y=(-1e10,1e10),max_y=(-1e10,1e10),label='plain',unit='plain',format='format',ticks_y=(2,100),thickness=(0.25,20),point_size=(0,40),autoscale='bool',visible='bool',constant='bool',show_axis='bool',group='plain',color='color',source_id=(1,2**63-1)),
 'driver':dict(endpoint='endpoint',keepalive_ms=(1000,3600000),read_ms=(100,3600000),resubscribe_ms=(1000,3600000),read_limit=(1,10000),publish_limit=(1,10000),nodes_per_query=(1,10000),parallel='bool'),
 'module':dict(ip='ipv4',timeout_ms=(100,120000),retries=(0,10),request_size=(1,100))}
INTEGERS={'min_ms','max_ms','autosave_ms','ticks','severity','source_id','ticks_y',*(RULES['driver'].keys()-{'endpoint','parallel'}),*(RULES['module'].keys()-{'ip'})}

def schema():
    def spec(k,r):
        if type(r)==tuple:return dict(type='integer' if k in INTEGERS else 'number',minimum=r[0],maximum=r[1])
        return dict(type=r)
    return dict(kinds={kind:{k:spec(k,r) for k,r in fields.items()} for kind,fields in RULES.items()},
        rules=['Plain text only, 1..180 characters. Colors #RRGGBB or #AARRGGBB.',
        'Use all four increasing range endpoints for scaling. Driver settings and channel addresses need allow_driver. No device access or credentials.',
        'A pen source change needs allow_rebind and a permutation of the selected source_id values within one trend.',
        'Inspect locked fields before editing. Limits on structured variables are read-only.',
        'Explicit library and shared flags required when applicable. Confirm archive impact before applying.'])

def validate(batch):
    w.unique([i.id for i in batch.items],48)
    request=batch.model_dump()
    for item in request['items']:
        kind=item['kind'];fields=item['fields']
        if kind in ('driver','module') or set(fields)&{'node_id','oid'}:
            check(batch.allow_driver,'confirm offline driver edit')
        if 'source_id' in fields:check(batch.allow_rebind,'confirm pen signal swap')
        for key,v in fields.items():
            rule=RULES[kind].get(key)
            check(rule,'unsupported design field '+key[:60])
            if rule=='bool':check(type(v)==bool,'expected Boolean')
            elif rule in ('node_id','oid','endpoint','ipv4','format'):
                check(literal(rule,v),'invalid '+key)
            elif rule=='color':
                check(isinstance(v,str) and re.fullmatch('#[a-fA-F0-9]{6}(?:[a-fA-F0-9]{2})?',v),'invalid color')
                fields[key]=('#FF'+v[1:] if len(v)==7 else v).upper()
            elif rule=='plain':
                check(isinstance(v,str) and v==v.strip() and 1<=len(v)<=180 and not v.startswith(('=','-','+','@')) and
                      all(x.isprintable() and x not in '{}<>\\' for x in v),'plain design text required')
            else:
                check(type(v) in ((int,) if key in INTEGERS else (int,float)) and rule[0]<=v<=rule[1] and isfinite(v),'invalid '+key)
        if kind=='channel' and (set(fields).intersection(SCALE) or fields.get('scaling')):
            check(all(k in fields for k in SCALE) and fields['raw_min']<fields['raw_max'] and fields['scaled_min']<fields['scaled_max'],'supply both increasing ranges')
    return request

def audit(items,rows):
    check([x['id'] for x in rows]==[x['id'] for x in items],'editor selection mismatch')
    changes=[]
    for req,row in zip(items,rows,strict=True):
        fields=req['fields']
        check(req['kind']==row['kind'] and not set(fields).intersection(row['locked']),'protected field')
        old=row['before'];new=row['after']
        check(new==dict(old,**fields),'editor rejected changes or changed another field on '+str(row['id']))
        if row['kind']=='pen' and 'min_y' in new and 'max_y' in new and (not new.get('autoscale') or set(fields)&{'min_y','max_y'}):
            check(new['min_y']<new['max_y'],'invalid pen range')
        if row['kind']=='archive':
            check(new['max_ms']==0 or new['min_ms']<=new['max_ms'],'check archive interval order')
            check(new['max_ms']>0 or new.get('on_change') or new.get('all_samples'),'select change or all samples without periodic writes')
            check(not new['percent'] or new['deadband']<=100,'deadband percent')
        changes.extend(dict(id=row['id'],kind=row['kind'],field=k,before=old[k],after=v) for k,v in fields.items() if old[k]!=v)
    return changes

def detail(rows):
    return [{**{k:v for k,v in row.items() if k not in ('before','after','links','consumers')},
        'values':row['after'],'links':row['links'][:128],'link_count':len(row['links']),
        'archive_users':row['consumers'][:128],'archive_user_count':len(row['consumers']),
        'editable':sorted(set(RULES[row['kind']]).intersection(row['after'])-set(row['locked']))} for row in rows]

def journal_review(items,mode):
    reports=[]
    for row in items:
        check(row['kind']=='journal','select journal controls only')
        v=row['values']
        issues=[]
        archive=v.get('use_archive')
        actual='unknown' if archive is None else 'archive' if archive else 'current'
        if actual=='unknown':issues.append('mode_unresolved')
        elif mode!='any' and actual!=mode:issues.append('mode_mismatch')
        glob=v.get('global_scope')
        obj=v.get('object_override_present')
        scope='node' if glob is True else ('unknown' if glob is None or obj is None else 'object_override' if obj else 'owner_subtree')
        if scope=='unknown':issues.append('scope_unresolved')
        if glob and obj:issues.append('global_and_object')
        if 'show_list' in row['locked'] or v.get('show_list') is None:issues.append('list_visibility_unresolved')
        elif not v['show_list']:issues.append('message_list_hidden')
        reports.append(dict(id=row['id'],template=row['template'],archive_mode=actual,configured_scope=scope,
                            time_filter=v.get('time_filter'),issues=issues))
    return dict(items=reports,with_findings=sum(bool(x['issues']) for x in reports),
                expected_mode=mode,coverage='Static flags only. Message filters, permissions, target identity and Runtime visibility are not verified.')

def operate(rev,ids=None,batch=None,plan_id=None):
    if batch is not None:
        request=validate(batch)
        ids=[t.id for t in batch.items]
    else:w.unique(ids,48)
    with store.editor_lock():
        head=w.active(rev)
        with_query=dict(items=[dict(id=i) for i in ids])
        if batch is not None:
            token=m.signature([store.VERSION,'design',rev,head['files'],request])
            if plan_id is not None:check(token==plan_id,'design plan mismatch')
        with n.scratch(n.directory(rev),head['files']) as job:
            def call(query):return store.invoke(job,'native',dict(job=job,design=query))
            if batch is None:
                rows=call(with_query)
                check(ids==[x['id'] for x in rows],'selection mismatch')
                return dict(revision=rev,items=detail(rows))
            rows=call(request)
            diff=audit(request['items'],rows)
            saved=False
            if diff:
                reopened=call(with_query)
                check(reopened==[dict(x,before=x['after']) for x in rows],'design or link mismatch on reopen')
                if plan_id is not None:
                    n.publish(job,head['rows'],rev,design_summary=summarize(diff))
                    saved=True
            return dict(revision=job if saved else rev,parent_revision=rev,plan_id=token,changes=diff,
                        items=detail(rows),saved=saved,verified=True,checked_links=sum(len(r['links']) for r in rows))

def catalog(rev,kind,read_db,offset,limit,text,screen,after_id):
    check(0<=offset<=250000 and 1<=limit<=100 and 0<=after_id<2**63,'catalog bounds')
    check(len(text)<=100 and all(c.isprintable() for c in text),'invalid query')
    if screen is not None:
        w.unique([screen])
        check(kind in ('graphic','trend','journal'),'screen filter only for controls')
    with store.editor_lock():
        h=w.active(rev)
        with n.scratch(n.directory(rev),h['files']) as job:
            with read_db(next(n.directory(job).glob('*.fdb'))) as q:
                types=dict(q('select name,typeid from types'))
                labels=['MasterSCADA.'+TYPES[kind]]
                if kind=='storage':labels.append('MasterSCADA.System.EventsArchive')
                keys=[types[k] for k in labels if k in types]
                if not keys:return dict(revision=rev,items=[],more=False)
                sql="""select first ? skip ? i.itemid,substring(d."VALUE" from 1 for 120),o.sourceid,
                    substring(r."VALUE" from 1 for 80),owner.sourceid
                    from items i left join propsstr d on d.itemid=i.itemid and d.typeid=?
                    left join links o on o.targetid=i.itemid and o.typeid=?
                    left join links owner on owner.targetid=o.sourceid and owner.typeid=?
                    left join links ref on ref.sourceid=i.itemid and ref.typeid=?
                    left join propsstr r on r.itemid=ref.targetid and r.typeid=?
                    where i.typeid in ("""+','.join('?' for _ in keys)+') and i.itemid>?'
                args=[limit+1,offset,types['DisplayName'],types['Own'],types['Own'],types['Reference'],types['DisplayName'],*keys,after_id]
                if screen is not None:
                    sql+=' and owner.sourceid=?';args.append(screen)
                if kind in ('trend','graphic'):
                    sql+=(' and ' if kind=='trend' else ' and not ')+"""(coalesce(substring(r."VALUE" from 1 for 80),'') in (?,?))"""
                    args+=['Тренд','Дискретный тренд']
                if kind=='pen':
                    sql+=' and exists(select 1 from propsstr pn where pn.itemid=o.sourceid and pn.typeid=? and pn."VALUE"=?)'
                    args.extend([types['RefName'],'PensData'])
                if kind=='limits':
                    sql+=' and exists(select 1 from propsnum pn where pn.itemid=i.itemid and pn.typeid=?)'
                    args.append(types.get('HiHiPriority',-1))
                if text:
                    sql+=' and (d."VALUE" containing ? or r."VALUE" containing ?)'
                    args.extend([text,text])
                rows=q(sql+' order by i.itemid',*args)
                return dict(revision=rev,kind=kind,more=len(rows)>limit,items=[
                    dict(id=i,name=name,parent=parent,prototype=proto,screen=win if kind in ('graphic','trend','journal') else None)
                    for i,name,parent,proto,win in rows[:limit]],scope='Stored entries may include libraries or inherited instances. Check native_design_read before changes.')


PROJECTION={'screen':['fill'],'graphic':['font_size'],'trend':['ticks','tick_height','axis_width','scrollbar'],
    'journal':['show_filter','show_legend','show_toolbar','show_status'],'archive':list(RULES['archive']),
    'alarm':['severity'],'channel':[*SCALE,'scaling']}

def projection(rows):
    index={x['kind']:x for x in rows}
    check(len(rows)==len(index) and index.keys()==PROJECTION.keys(),'select one item of each bench kind')
    check(index['graphic']['template']=='Текст' and index['trend']['template']=='Дискретный тренд'
          and index['journal']['template']=='Архивный журнал','unsupported widget for this test')
    edits=[]
    for kind,keys in PROJECTION.items():
        item=index[kind]
        check(set(keys)<=item['values'].keys() and not set(keys).intersection(item['locked']),'missing or bound bench field')
        edits.append(Edit(id=item['id'],kind=kind,fields={k:item['values'][k] for k in keys}))
    pure=validate(Batch(items=edits))['items']
    cfg={x['kind']:x['fields'] for x in pure}
    cfg['alarm']['message']='Bench threshold'
    size=cfg['graphic']['font_size']
    check(int(size)==size,'bench needs an integer font size')
    cfg['graphic']['font_size']=int(size)
    scale=cfg.pop('channel')
    check(scale['scaling'] and all(abs(scale[k])<=1e6 for k in SCALE)
        and all(scale[b]-scale[a]>=1 for a,b in [SCALE[:2],SCALE[2:]]),'bench needs enabled, bounded ranges')
    check(cfg['archive']['min_ms']<=5000 and cfg['archive']['on_change'],'bench needs on_change and min_ms <= 5000')
    return cfg,scale

def decimal(v):
    s=format(v,'.10f').rstrip('0')
    return s+'0' if s.endswith('.') else s
def fixture(cfg,scale):
    tags=[dict(name=k,type=t,value='False' if t=='BOOL' else '0') for k,t in [('ScanNo','INT'),('Raw','REAL'),('Level','REAL'),('Fault','BOOL')]]
    pins=[dict(name=t['name'],direction='output',type=t['type'],initial=t['value']) for t in tags]
    config=[dict(kind=k,fields=v) for k,v in cfg.items()]
    a,b,c,d=(decimal(scale[k]) for k in SCALE)
    body=f"""ScanNo := ScanNo + 1;
Raw := ({a}) + INT_TO_REAL(ScanNo MOD 100) * (({b}) - ({a})) / 100.0;
Level := (Raw - ({a})) * (({d}) - ({c})) / (({b}) - ({a})) + ({c});
Fault := Level >= (({c}) + ({d})) / 2.0;"""
    return dict(steps=[dict(op='isolate_example'),dict(op='object',name='ProcessBench',parent=[],parameters=tags),
          dict(op='screen',name='Panel',parent=['ProcessBench'],width=1000,height=740,background=cfg['screen']['fill'],
            elements=[dict(kind='Текст',name='Label',x=20,y=10,width=800,height=58,fill='#FFFFFFFF',text='Simulation',color='#FF19364B',font_size=cfg['graphic']['font_size'])]),
          dict(op='structured',parent=['ProcessBench'],unit=dict(name='BenchModel',variables=pins,blocks=[],definitions=[],body=body,feeds=[])),
          dict(op='design_test',design=dict(items=config)),dict(op='startup',parent=['ProcessBench'],name='Panel')])

def judge_packets(rows,scale):
    # Fault is a held Boolean. The three changing numeric values must be in one notification.
    complete=[]
    for row in rows:
        fields=row.get('_packet')
        check(type(fields)==list,'missing packet metadata')
        if all(fields.count(k)==1 for k in ('ScanNo','Raw','Level')):
            complete.append(row)
    check(len(complete)*100>=95*len(rows),'insufficient complete packets')
    report=judge_trace(complete,scale)
    report.update(packets=len(rows),complete_packets=len(complete),partial_or_duplicate=len(rows)-len(complete))
    return report

def judge_trace(rows,scale):
    a,b,c,d=(scale[k] for k in SCALE)
    checked={}
    for row in rows:
        scan=row.get('ScanNo')
        if not scan:continue
        step=scan%100
        for key,v,span in [('Raw',a+(b-a)*step/100,b-a),('Level',c+(d-c)*step/100,d-c)]:
            check(type(row.get(key)) in (int,float) and abs(row[key]-v)<=max(0.0001,abs(v)*2e-6,span*2e-6),'unexpected '+key)
        check(row.get('Fault') is (step>=50),'threshold mismatch')
        checked[scan]=row['Fault']
    states=[checked[i] for i in sorted(checked)]
    transitions=sum(a!=b for a,b in zip(states,states[1:]))
    check(len(states)>=110 and min(states.count(v) for v in (True,False))>=30 and transitions>=3,'incomplete cycle')
    return dict(scans=len(states),active=sum(states),transitions=transitions,scale_verified=True)

def read_history(db,level,scale):
    values=[r[0] for r in db.execute("""select d.value from data_raw d join items i on i.id=d.archive_itemid
           where i.itemid=? and d.layer=0 and d.status_code=0 order by d.source_time limit 5000""",(level,))]
    c,d=scale['scaled_min'],scale['scaled_max']
    check(len(set(values))>=3 and all(type(v) in (float,int) and c-0.001<=v<=d+0.001 and
        abs((v-c)*100/(d-c)-round((v-c)*100/(d-c)))<=.002 for v in values),'insufficient or invalid archived samples')
    return dict(samples=len(values),minimum=min(values),maximum=max(values))

def test(rev,ids):
    check(os.getenv('MS4D_TRUSTED_TEST_HOST')=='1','trusted test host required')
    check(len(ids)==7,'seven bench IDs required')
    rows=operate(rev,ids=ids)['items']
    cfg,scale=projection(rows)
    return run_fixture(rev,cfg,scale)

def alarm_test(rev,alarm):
    check(os.getenv('MS4D_TRUSTED_TEST_HOST')=='1','trusted test host required')
    x=operate(rev,ids=[alarm])['items'][0]
    check(x['kind']=='alarm' and 'severity' in x['editable'],'select an alarm with a static priority')
    severity=x['values']['severity']
    check(type(severity)==int and 1<=severity<=2147483647,'invalid alarm priority')
    cfg=dict(screen=dict(fill='#FFF3F7F9'),graphic=dict(font_size=16),
             trend=dict(ticks=6,axis_width=2),journal=dict(show_legend=True,show_toolbar=True),
             archive=dict(deadband=1.5,min_ms=1000,max_ms=240000),
             alarm=dict(message='Bench threshold',severity=severity))
    scale=dict(scaling=True,raw_min=0,raw_max=10000,scaled_min=0,scaled_max=1200)
    return dict(run_fixture(rev,cfg,scale),source_alarm=alarm,projected_fields=['severity'])

def run_fixture(rev,cfg,scale):
    req=fixture(cfg,scale)
    with store.editor_lock():
        w.active(rev)
        src,base=store.checked('baseline')
        with store.stage_from(src,base['sha256']) as stage:
            created=store.invoke(stage.name,'apply',req)
            check(all(created['results'][i]['created'] for i in [1,3]),'fresh test object required')
            saved=store.invoke(stage.name,'verify',req)
            check(not saved['changed'],'fixture changed')
            controls=saved['results'][4]
            check({x['kind'] for x in controls}==cfg.keys() and len(controls)==len(cfg),'missing controls')
            for x in controls:
                check(all(x['after'].get(k)==v for k,v in cfg[x['kind']].items()),'bench readback mismatch')
            folder=n.st.build(store,stage)
            outputs=[[x['id'],x['name'],x['type']] for x in saved['results'][1]['parameters']]
            rt=n.demo_bench.run(store,folder,outputs,{'finish':[0,265]}, {},judge=lambda rows:judge_trace(rows,scale))
            level=next(i for i,name,_ in outputs if name=='Level')
            history=p.archive_read(store.local(folder/'bench'/'data.db'),lambda db:read_history(db,level,scale))
            alarm=next(x['id'] for x in controls if x['kind']=='alarm')
            events=read_events(folder/'bench'/'EventsData.db',alarm,cfg['alarm']['severity'])
            return dict(revision=rev,passed=events['verified'],settings=cfg,scale=scale,compiled=True,plc_connections_limit=0,
                runtime=rt,history=history,events=events,
                scope='Synthetic ST scaling, threshold and history. Selected properties only. No source project execution, channel driver, GUI rendering or operator interaction.')

def read_events(file,alarm,severity):
    import sqlite3
    from contextlib import closing
    if not file.exists():return dict(verified=False,records=0)
    file=store.local(file)
    with closing(sqlite3.connect(file.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
        db.execute('pragma query_only=ON')
        db.execute('pragma trusted_schema=OFF')
        rows=db.execute("""select r.UpdateType,r.Time,r.ActiveTime,r.InActiveTime,r.Severity,r.Message
              from events_recs r join events_alarms a on r.ArchiveAlarmId=a.ArchiveAlarmId
              where a.ItemId=? order by r.RecId limit 1000""",(alarm,)).fetchall()
    # Runtime updates Active in earlier records when an occurrence closes.
    # Verify paired changes by their own timestamp, not the current flag.
    starts=stops=0
    pending=None
    last=0
    ok=True
    durations=[]
    for op,t,on,off,level,msg in rows:
        if level!=severity or msg!='Bench threshold' or type(t)!=int or t<=last:
            ok=False
            break
        if op==1 and t==on and pending is None:
            pending=t
            starts+=1
        elif op==2 and t==off and pending is not None and pending==on:
            durations.append(round((t-on)/10000,2))
            pending=None
            stops+=1
        else:
            ok=False
            break
        last=t
    return dict(verified=ok and starts>=2 and stops>=1,records=len(rows),alarm_id=alarm,
                active=starts,inactive=stops,durations_ms=durations,severity=severity)


LayoutMode=Literal['left','right','top','bottom','center_x','center_y','equal_width','equal_height','distribute_x','distribute_y','move']

def arrange(rows,mode,dx=0,dy=0):
    check(2<=len(rows)<=48 and all(x['kind'] in ('graphic','journal','trend') and len(x['path'])>=3
          for x in rows),'select 2..48 controls')
    check(len({tuple(x['path'][1:3]) for x in rows})==1,'select controls in one container')
    check((mode=='move')==bool(dx or dy) and -16384<=dx<=16384 and -16384<=dy<=16384,'offsets for move only')
    boxes=[x['values'] for x in rows]
    check(all(all(type(b.get(k)) in (int,float) and isfinite(b[k]) for k in ('x','y','width','height'))
              and min(b['width'],b['height'])>0 for b in boxes),'explicit geometry required')
    anchor=boxes[0]
    proposed=[]
    if mode.startswith('distribute'):
        check(len(rows)>=3,'select at least three controls')
        axis=mode[-1]
        size='width' if axis=='x' else 'height'
        order=sorted(range(len(rows)),key=lambda i:boxes[i][axis])
        start=boxes[order[0]][axis]
        end=boxes[order[-1]][axis]+boxes[order[-1]][size]
        gap=(end-start-sum(b[size] for b in boxes))/(len(rows)-1)
        check(gap>=0,'insufficient space without overlap')
        cursor=start
        new={}
        for i in order:
            new[i]=round(cursor,4)
            cursor+=boxes[i][size]+gap
        proposed=[{axis:new[i]} if i not in (order[0],order[-1]) else {} for i in range(len(rows))]
    else:
        for b in boxes:
            proposed.append({
                'left':{'x':anchor['x']},'right':{'x':anchor['x']+anchor['width']-b['width']},
                'top':{'y':anchor['y']},'bottom':{'y':anchor['y']+anchor['height']-b['height']},
                'center_x':{'x':anchor['x']+(anchor['width']-b['width'])/2},
                'center_y':{'y':anchor['y']+(anchor['height']-b['height'])/2},
                'equal_width':{'width':anchor['width']},'equal_height':{'height':anchor['height']},
                'move':{'x':b['x']+dx,'y':b['y']+dy}}[mode])
    edits=[]
    for row,b,changes in zip(rows,boxes,proposed,strict=True):
        fields={k:v for k,v in changes.items() if b[k]!=v}
        check(not set(fields).difference(row['editable']),'geometry is locked')
        if fields:edits.append(Edit(id=row['id'],kind=row['kind'],fields=fields))
    return dict(mode=mode,changed=len(edits),batch=validate(Batch(items=edits)) if edits else None,
                library_confirmation_required=any(x['scope']=='library' for x in rows))

def compare(rev,ids):
    w.unique(ids,48)
    with store.editor_lock():
        h=w.active(rev)
        check(h['parent'],'no parent revision')
        parent=w.receipt(h['parent'])[0]
        check(w.info(parent)['project_guid']==w.info(h)['project_guid'],'different project')
        def read(meta):
            with n.scratch(n.directory(meta['revision']),meta['files']) as job:
                rows=store.invoke(job,'native',dict(job=job,design=dict(items=[dict(id=i) for i in ids])))
                check([x['id'] for x in rows]==ids,'selection mismatch')
                return rows
        old,new=read(parent),read(h)
        changes=[]
        for a,b in zip(old,new,strict=True):
            check(a['kind']==b['kind'],'type mismatch')
            fields=sorted(a['after'].keys()|b['after'].keys())
            changes.append(dict(id=b['id'],kind=b['kind'],
                fields=[dict(field=k,before=a['after'].get(k),after=b['after'].get(k)) for k in fields
                        if a['after'].get(k)!=b['after'].get(k)],
                links_changed=a['links']!=b['links'],consumers_changed=a['consumers']!=b['consumers'],
                structure_changed=any(a[k]!=b[k] for k in ('path','template','scope','name','locked'))))
        return dict(revision=rev,parent_revision=h['parent'],items=changes)

def literal(rule,v):
    if type(v)!=str or not 1<=len(v)<=512 or v!=v.strip() or not v.isprintable():return False
    if rule=='node_id':
        m=re.fullmatch(r'ns=(0|[1-9][0-9]{0,4});(i|s|g)=(.+)',v)
        if not m or int(m[1])>65535:return False
        if m[2]=='i':return bool(re.fullmatch(r'0|[1-9][0-9]{0,9}',m[3])) and int(m[3])<2**32
        if m[2]=='g':return bool(re.fullmatch(r'[\da-fA-F]{8}(-[\da-fA-F]{4}){3}-[\da-fA-F]{12}',m[3],re.ASCII))
        return bool(re.fullmatch(r'[\w. |:/,\[\]()-]+',m[3]))
    if rule=='oid':
        arcs=v.lstrip('.').split('.')
        return (not v.startswith('..') and 2<=len(arcs)<=128 and all(re.fullmatch(r'0|[1-9][0-9]{0,9}',x)
                and int(x)<2**32 for x in arcs) and int(arcs[0])<=2 and (arcs[0]=='2' or int(arcs[1])<40))
    if rule=='ipv4':
        try:ip=ipaddress.IPv4Address(v)
        except ValueError:return False
        return not (ip.is_unspecified or ip.is_multicast or ip.is_reserved)
    if rule=='endpoint':
        m=re.fullmatch(r'opc\.tcp://([a-zA-Z0-9.-]+):([1-9][0-9]{0,4})(?:/[A-Za-z0-9_.-]*)*',v)
        if not m or int(m[2])>65535 or len(m[1])>253 or '..' in v:return False
        if re.fullmatch('[0-9.]+',m[1]):return literal('ipv4',m[1])
        return all(re.fullmatch(r'[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?',p) for p in m[1].split('.'))
    return rule=='format' and bool(re.fullmatch('[fFnNeEgG][0-9]',v))

def pens(rev,trend):
    w.unique([trend])
    with store.editor_lock():
        head=w.active(rev)
        with n.scratch(n.directory(rev),head['files']) as job:
            rows=store.invoke(job,'native',dict(job=job,design=dict(items=[],trend_id=trend)))
            check(all(r['kind']=='pen' and r['path'][3]==trend for r in rows),'invalid pen path')
            return dict(revision=rev,trend=trend,items=detail(rows))

def swap(rev,trend,first,second):
    w.unique([first,second])
    data=pens(rev,trend)
    refs={x['id']:x['values'].get('source_id') for x in data['items']}
    check(refs.get(first) and refs.get(second) and refs[first]!=refs[second],'two distinct bound pens required')
    return dict(revision=rev,trend=trend,batch=Batch(items=[
        Edit(id=i,kind='pen',fields={'source_id':refs[j]}) for i,j in [(first,second),(second,first)]]).model_dump(),
        instructions='Set allow_rebind after inspecting both sources, then call native_design_plan. Bound colors stay on their original pens.')

def rewrite(rows,prefix,replacement):
    check(1<=len(prefix)<=200 and 1<=len(replacement)<=200 and prefix!=replacement
          and prefix.isprintable() and replacement.isprintable(),'distinct, non-empty address prefixes required')
    items=[]
    seen=set()
    for x in rows:
        key={'snmp':'oid','opcua':'node_id'}.get(x['driver'])
        check(x['kind']=='channel' and key in x['editable'],'select editable OPC UA or SNMP channels')
        old=x['values'][key]
        check(old.startswith(prefix),'prefix not found on channel '+str(x['id']))
        new=replacement+old[len(prefix):]
        check(literal(key,new),'invalid rewritten address')
        parent=x['path'][1]
        target=(parent,key,address_key(x['driver'],new))
        check(target not in seen,'duplicate target in selection')
        seen.add(target)
        items.append(Edit(id=x['id'],kind='channel',fields={key:new}))
    return Batch(items=items).model_dump()

class AddressRow(p.Strict):
    channel:w.Id
    owner:w.Id
    driver:Literal['opcua','snmp']
    address:str=Field(min_length=1,max_length=512)
    proposed:str|None=Field(default=None,min_length=1,max_length=512)

def address_key(driver,value):
    check(literal('oid' if driver=='snmp' else 'node_id',value),'invalid channel address literal')
    if driver=='snmp':return value.lstrip('.')
    if ';g=' in value:return value.lower()
    return value

def address_review(rows):
    check(1<=len(rows)<=512,'select 1..512 channel rows')
    w.unique([r.channel for r in rows],512)
    before={}
    after={}
    touched=set()
    identical=[]
    for r in rows:
        key=address_key(r.driver,r.address)
        next_key=key if r.proposed is None else address_key(r.driver,r.proposed)
        before.setdefault((r.owner,r.driver,key),[]).append(r.channel)
        after.setdefault((r.owner,r.driver,next_key),[]).append(r.channel)
        if next_key!=key:touched.add(r.channel)
        elif r.proposed is not None:identical.append(r.channel)
    def collisions(groups):
        return [dict(owner=k[0],driver=k[1],channels=sorted(ids),changed=any(i in touched for i in ids))
                for k,ids in groups.items() if len(ids)>1]
    current=collisions(before)
    future=collisions(after)
    return dict(checked=len(rows),before=current,after=future,changed=sorted(touched),equivalent=sorted(identical),
                valid=not future,blocked=any(x['changed'] for x in future),
                scope='Supplied channels grouped by immediate parent and driver only. An alias may be intentional. No network access.')

def address_preview(rev,ids,prefix,replacement,neighbors=None):
    neighbors=neighbors or []
    w.unique(ids,48)
    w.unique(ids+neighbors,48)
    rows=operate(rev,ids=ids+neighbors)['items']
    by_id={x['id']:x for x in rows}
    check(len(rows)==len(by_id) and set(by_id)==set(ids+neighbors),'channel selection mismatch')
    batch=rewrite([by_id[i] for i in ids],prefix,replacement)
    targets={x['id']:x['fields'] for x in batch['items']}
    checks=[]
    for row in rows:
        driver=row.get('driver')
        key={'snmp':'oid','opcua':'node_id'}.get(driver)
        check(row['kind']=='channel' and key in row['values'] and len(row['path'])>=2,'missing or unsupported comparison channel')
        checks.append(AddressRow(channel=row['id'],owner=row['path'][1],driver=driver,
                    address=row['values'][key],proposed=targets.get(row['id'],{}).get(key)))
    result=address_review(checks)
    return dict(revision=rev,batch=None if result['blocked'] or not result['changed'] else batch,
                review=result,neighbors=neighbors,
                instructions='Only selected channels and explicit neighbors were compared. Resolve target conflicts before planning. Review the batch and enable allow_driver only for approved offline edits.')

def summarize(changes):
    """Only counts and public schema keys. Never store raw values in the revision log."""
    from datetime import datetime,timezone
    fields={}
    for x in changes:
        kind=x['kind']
        key=x['field']
        check(key in RULES[kind] or (kind=='limits' and key in SCALE_FIELDS) or (kind=='graphic' and key=='display_source') or (kind=='alarm' and key=='create') or (kind=='archive' and key in ('enabled','template','create')) or (kind=='pen' and key in ('append','remove')),'unknown summary field')
        group=fields.setdefault(kind,{})
        group[key]=group.get(key,0)+1
    return dict(utc=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
                objects=len({x['id'] for x in changes}),fields=fields)

def journal_entry(h):
    from datetime import datetime
    out=dict(revision=h['revision'],parent=h['parent'],recorded=False)
    check(h['parent'] is None or (type(h['parent'])==str and re.fullmatch('[a-f0-9]{32}',h['parent'])),'invalid parent')
    if 'design_summary' not in h:return out
    s=h['design_summary']
    check(type(s)==dict and set(s)=={'utc','objects','fields'} and type(s['utc'])==str and len(s['utc'])==20
          and type(s['objects'])==int and 1<=s['objects']<=256 and type(s['fields'])==dict and s['fields'],'invalid summary')
    try:stamp=datetime.strptime(s['utc'],'%Y-%m-%dT%H:%M:%SZ')
    except ValueError:raise p.ToolError('Invalid summary date') from None
    if s['objects']>48:
        check(set(s['fields'])=={'archive'} and type(s['fields']['archive'])==dict and
              set(s['fields']['archive'])<={'enabled','template'},'oversize summary')
    total=0
    for name,group in s['fields'].items():
        check(name in RULES and type(group)==dict and group,'invalid summary kind')
        for field,count in group.items():
            check((field in RULES[name] or (name=='limits' and field in SCALE_FIELDS) or (name=='graphic' and field=='display_source') or (name=='alarm' and field=='create') or (name=='archive' and field in ('enabled','template','create')) or (name=='pen' and field in ('append','remove'))) and type(count)==int and 1<=count<=s['objects'],'invalid summary count')
            total+=count
    check(s['objects']<=total<=s['objects']*20,'invalid summary total')
    return dict(out,recorded=True,utc=stamp.strftime('%Y-%m-%dT%H:%M:%SZ'),objects=s['objects'],changes=total,fields=s['fields'])

def journal(rev,limit=12):
    check(type(limit)==int and 1<=limit<=32,'journal limit 1..32')
    with store.editor_lock():
        h=w.active(rev)
        guid=w.info(h)['project_guid']
        entries=[]
        seen=set()
        while h:
            key=h['revision']
            check(key not in seen,'history cycle')
            seen.add(key)
            check(w.info(h)['project_guid']==guid,'different project')
            entries.append(journal_entry(h))
            if not h['parent'] or len(entries)==limit:break
            h=w.receipt(h['parent'])[0]
        check(h['parent'] not in seen,'history cycle')
        return dict(revision=rev,entries=entries,earlier=h['parent'],scope='Active ancestry only. Missing summaries are legacy or non-design revisions. No raw values or item IDs.')

class ArchivePreset(p.Strict):
    name:str=Field(min_length=1,max_length=48)
    min_ms:StrictInt=Field(default=1000,ge=0,le=86400000)
    max_ms:StrictInt=Field(default=60000,ge=0,le=86400000,description='Zero disables forced periodic samples. Enable on_change or all_samples in that case.')
    on_change:StrictBool=True
    deadband:StrictInt|StrictFloat=0
    percent:StrictBool=False
    on_shutdown:StrictBool=True
    all_samples:StrictBool=False

def preset_request(preset):
    name=preset.name
    check((name[0].isalpha() or name[0]=='_') and name==name.strip() and
          all(c.isalpha() or c.isdecimal() or c in '_ -' for c in name),'invalid archive template name')
    check(preset.max_ms==0 or preset.min_ms<=preset.max_ms,'archive period order')
    check(preset.max_ms>0 or preset.on_change or preset.all_samples,'select change or all samples without periodic writes')
    check(not preset.percent or preset.deadband<=100,'deadband percentage')
    fields=preset.model_dump(exclude={'name'})
    validate(Batch(items=[Edit(id=1,kind='archive',fields=fields)]))
    return dict(new_archive=name,items=[dict(id=0,kind='archive',fields=fields)])

def archive_preset(rev,preset,plan_id=None):
    request=preset_request(preset)
    fields=request['items'][0]['fields']
    with store.editor_lock():
        h=w.active(rev)
        token=m.signature([store.VERSION,'archive template',rev,h['files'],request])
        if plan_id is not None:check(token==plan_id,'archive template plan mismatch')
        with n.scratch(n.directory(rev),h['files']) as job:
            def run(query):return store.invoke(job,'native',dict(job=job,design=query))
            result=run(request)
            row,=result['rows']
            i=row['id']
            check(i>0 and row['kind']=='archive' and row['scope']=='library' and row['name']==preset.name,
                  'unexpected archive template identity')
            created=result['created']
            check(all(k in row['after'] and row['after'][k]==v for k,v in fields.items()),
                  'archive configuration differs, use native_design_plan for an existing template')
            if created:
                check(not row['consumers'],'new template has consumers')
                audit([dict(id=i,kind='archive',fields=fields)],[row])
                check(run(dict(items=[dict(id=i)]))==[dict(row,before=row['after'])],'archive template changed on reopen')
            else:check(row['before']==row['after'],'existing template modified')
            publish=bool(created and plan_id is not None)
            if publish:
                summary=summarize([dict(id=i,kind='archive',field='create')])
                n.publish(job,h['rows'],rev,design_summary=summary)
            return dict(revision=job if publish else rev,parent_revision=rev,plan_id=token,verified=True,saved=publish,
                        action='create' if created else 'unchanged',template=detail([row])[0],
                        periodic_enabled=preset.max_ms>0,
                        change_only=not preset.max_ms and preset.on_change and not preset.all_samples,
                        scope='Local archive template only. No signals assigned. Use the saved ID for bindings.')

class ArchiveTarget(p.Strict):
    id:w.Id
    expected_enabled:StrictBool
    expected_template:StrictInt=Field(ge=0,lt=2**63,description='Current template ID. Use zero for no template.')
    enabled:StrictBool
    template:w.Id|None=None

def verify_archives(request,change):
    before,after=change['before'],change['after']
    check([r['id'] for r in request]==[r['id'] for r in before]==[r['id'] for r in after],'unexpected archive selection')
    changes=[]
    for item,a,b in zip(request,before,after):
        if 'enabled' not in item:
            check(a==b,'read changed archive settings')
            continue
        check(a['enabled'] is item['expected_enabled'] and a['template']==item['expected_template'],'archive precondition mismatch')
        check(b['enabled'] is item['enabled'] and b['template']==(item.get('template') or a['template']),'wrong archive result')
        check(not b['enabled'] or b['local_template'] and b['template']>0,'expected local template')
        exclude={'enabled','template','template_name','local_template'} if b['template']!=a['template'] else {'enabled'}
        check({k:v for k,v in a.items() if k not in exclude}=={k:v for k,v in b.items() if k not in exclude},'signal or links changed')
        for key in ['enabled','template']:
            if a[key]!=b[key]:changes.append(dict(kind='archive',id=a['id'],field=key,before=a[key],after=b[key]))
    check(bool(changes)==change['changed'],'unexpected archive dirty flag')
    return changes

def signal_archives(rev,ids=None,targets=None,plan_id=None):
    editing=targets is not None
    if editing:
        ids=[x.id for x in targets]
        check(all(x.enabled or x.template is None for x in targets),'disable preserves template')
    w.unique(ids,48)
    read=[dict(id=k) for k in ids]
    request=[x.model_dump(exclude_none=True) for x in targets] if editing else read
    with store.editor_lock():
        head=w.active(rev)
        token=m.signature([store.VERSION,'signal-archives',rev,head['files'],request]) if editing else None
        if plan_id is not None:check(editing and token==plan_id,'archive plan mismatch')
        with n.scratch(n.directory(rev),head['files']) as job:
            def invoke(items):return store.invoke(job,'native',dict(job=job,signal_archives=items))
            result=invoke(request)
            changes=verify_archives(request,result)
            if changes:
                reopened=invoke(read)
                verify_archives(read,reopened)
                check(result['after']==reopened['after'],'archive reopen mismatch')
            saved=bool(plan_id is not None and changes)
            if saved:n.publish(job,head['rows'],rev,design_summary=summarize(changes))
            rows=[dict({k:v for k,v in row.items() if k!='links'},tracked_links=len(row['links'])) for row in result['after']]
            return dict(revision=job if saved else rev,parent_revision=rev,plan_id=token,saved=saved,
                signals=rows,changes=changes,verified=True,scope='Stored local object attributes. Actual samples require separate Runtime verification.')

class InstanceFeed(p.Strict):
    source:w.Id
    target:w.Id

def verify_feeds(request,result):
    rows=result['rows']
    check([dict(source=r['source'],target=r['target']) for r in rows]==request,'feed mismatch')
    check(all(r['type'] in ('INT','BOOL','REAL','DINT') and type(r['added']) is bool and
              r['field']>0 and r['instance']>0 for r in rows),'unexpected feed')
    check(result['changed'] is any(r['added'] for r in rows),'feed dirty mismatch')
    return [dict(r,added=False) for r in rows]

def instance_feeds(rev,template,feeds,plan_id=None):
    w.unique([template])
    w.unique([r.target for r in feeds],32)
    check(not {r.source for r in feeds}.intersection(r.target for r in feeds),'source also used as a target')
    request=[r.model_dump() for r in feeds]
    with store.editor_lock():
        h=w.active(rev)
        token=m.signature([store.VERSION,'instance feeds',rev,h['files'],template,request])
        if plan_id is not None:check(token==plan_id,'instance feed plan mismatch')
        with n.scratch(n.directory(rev),h['files']) as job:
            def run(verify):
                assets=dict(template=template,feeds=request,verify_links=verify)
                return store.invoke(job,'native',dict(job=job,assets=assets))
            result=run(False)
            expected=verify_feeds(request,result)
            if result['changed']:
                reopened=run(True)
                verify_feeds(request,reopened)
                check(reopened['rows']==expected,'instance links differ on reopen')
            publish=bool(result['changed'] and plan_id is not None)
            if publish:n.publish(job,h['rows'],rev)
            return dict(revision=job if publish else rev,parent_revision=rev,plan_id=token,saved=publish,
                        links=result['rows'],verified=True,added=sum(r['added'] for r in result['rows']),
                        scope='Direct local ReadValue links only. No check of indirect dependencies inside program code.')

def map_fields(rows,owners,fields,archive_rows=None):
    from collections import Counter
    chosen=[r for r in rows if r['parent'] in owners]
    check(1<=len(chosen)<=32 and len(chosen)==len(owners)*len(fields) and
          len({r['id'] for r in chosen})==len(chosen),'select 1..32 direct instance fields')
    indexed={(r['parent'],r['name']):r for r in chosen}
    check(len(indexed)==len(chosen) and {(o,k) for o in owners for k in fields}==set(indexed),'instance field mismatch')
    ordered=[indexed[o,k] for o in owners for k in fields]
    names=[r['owner_name']+r['name'] for r in ordered]
    counts=Counter(x.casefold() for x in names)
    tags={}
    paths={}
    inputs=[]
    review=[]
    for r,name in zip(ordered,names):
        alias=name if re.fullmatch('[A-Za-z][A-Za-z0-9_]{0,47}',name) and counts[name.casefold()]==1 else 'Field'+str(r['id'])
        if alias.casefold() in {k.casefold() for k in tags}:alias='Id'+str(r['id'])
        check(alias.casefold() not in {k.casefold() for k in tags},'generated alias collision')
        key=(r['parent'],r['name'])
        state='candidate'
        archive_id=None
        if not r['enabled']:state='disabled'
        elif not re.fullmatch(r'[A-Za-zА-Яа-яЁё_][A-Za-zА-Яа-яЁё_0-9]{0,63}',r['name']):state='unsupported_path'
        elif archive_rows is not None:
            matches=archive_rows.get(key,[])
            if len(matches)==0:state='not_found'
            elif len(matches)>1:state='ambiguous'
            else:
                archive_id=matches[0]
                state='matched'
        approved=state in ('candidate','matched')
        if approved:
            tags[alias]=[r['id'],r['type']]
            paths[alias]=list(key)
            inputs.append(dict(id=r['id'],type=r['type']))
        review.append(dict(instance=r['parent'],owner=r['owner_name'],field=r['name'],parameter=r['id'],type=r['type'],
                           alias=alias if approved else None,state=state,archive_id=archive_id))
    return dict(bindings=review,all_selected=len(ordered)==len(inputs),checked_catalog=archive_rows is not None,
                profile_fragment=dict(tags=tags,instance_archives=paths),
                runtime_batches=[dict(expected=inputs[i:i+6]) for i in range(0,len(inputs),6)],
                scope='Direct instance fields. Check exact paths in GetVariableInfo. Matching archive keys do not prove revision identity, units or samples. No profile changes.')

class InstanceWindow(p.Strict):
    start_ms:StrictInt=Field(ge=1,lt=253402300800000)
    end_ms:StrictInt=Field(ge=1,lt=253402300800000)
    min_good:StrictInt=Field(default=1,ge=1,le=500000)
    max_gap_ms:StrictInt|None=Field(default=None,ge=1,le=2678400000)

def field_evidence(db,key,window,budget,points=None):
    # Both UTC millisecond endpoints included, as in runtime_archive_check.
    origin=p.ticks(p.datetime(1970,1,1,tzinfo=p.timezone.utc))
    start=origin+window.start_ms*10000
    stop=origin+(window.end_ms+1)*10000
    rows=db.execute("""select source_time,status_code,value from data_raw
        where archive_itemid=? and layer=0 and source_time>=? and source_time<?
        order by source_time limit ?""",(key,start,stop,budget[0]+1))
    from itertools import groupby
    count=bad=duplicates=unique=shutdowns=0
    first=last=last_shutdown=None
    minimum=maximum=None
    widest=0
    for t,samples in groupby(rows,key=lambda row:row[0]):
        check(type(t) is int and start<=t<stop,'invalid archive timestamp')
        n=0
        usable=False
        for _,status,value in samples:
            budget[0]-=1
            check(budget[0]>=0,'audit exceeds 500000 samples')
            count+=1
            n+=1
            if type(status) is int and status==0x00A80000:
                shutdowns+=1
                last_shutdown=(t-origin)//10000
            elif type(status) is not int or status!=0 or type(value) not in (float,int) or not isfinite(value):
                bad+=1
            else:usable=True
        duplicates+=n-1
        if n!=1 or not usable:continue
        if points is not None:points[t]=value
        if minimum is None or value<minimum['value']:minimum=dict(value=value,source_ms=(t-origin)//10000)
        if maximum is None or value>maximum['value']:maximum=dict(value=value,source_ms=(t-origin)//10000)
        if first is None:first=t
        else:widest=max(widest,t-last)
        last=t
        unique+=1
    skipped=db.execute("""select 1 from skipped_data_regions where archive_itemid=?
        and layer=0 and t_start<? and t_end>=? limit 1""",(key,stop,start)).fetchone() is not None
    gaps=None if first is None else dict(leading=(first-start)/10000,
        internal=widest/10000 if unique>1 else None,trailing=max(0,(stop-10000-last)/10000))
    issues=[]
    if unique<window.min_good:issues.append('insufficient_good')
    if bad:issues.append('invalid_samples')
    if shutdowns:issues.append('shutdown_marker')
    if duplicates:issues.append('duplicate_timestamps')
    if skipped:issues.append('skipped_regions')
    if window.max_gap_ms is not None and gaps and any(v is not None and v>window.max_gap_ms for v in gaps.values()):
        issues.append('gap_over_limit')
    return dict(records=count,unique_good=unique,invalid=bad,duplicates=duplicates,skipped=skipped,
                minimum=minimum,maximum=maximum,
                shutdown_markers=shutdowns,last_shutdown_ms=last_shutdown,
                first_ms=None if first is None else (first-origin)//10000,
                last_ms=None if last is None else (last-origin)//10000,
                gaps_ms=gaps,issues=issues,passed=not issues)

class CoverageSnapshot(p.Strict):
    archive:str
    archive_sha256:str=Field(pattern='^[a-f0-9]{64}$')
    audit:InstanceWindow

def check_snapshot(result,owners,project_guid,snapshot):
    audit=snapshot.audit
    check(0<=audit.end_ms-audit.start_ms<2678400000,'up to 31 days inclusive')
    dest={r['id']:r for r in result['signals']}
    sources={r['id']:r for r in result.get('origins',{}).get('providers',[])}
    selected={**dest,**sources}
    check(len(selected)<=48,'select up to 48 inputs including providers')
    def read(db):
        check(any(c[1].lower()=='path' for c in db.execute('pragma table_info(items)')),'archive lacks field paths')
        proofs={}
        budget=[500000]
        for i,r in selected.items():
            owner=owners.get(i)
            state=None
            key=None
            if not r['enabled']:state='disabled'
            elif r['type'] not in ('REAL','LREAL','INT','DINT','BOOL'):state='unsupported_type'
            elif not owner or owner[1]!=r['parent']:state='unknown_owner'
            elif owner[0]=='MasterSCADA.Object':key=(i,'')
            elif owner[0]=='MasterSCADA.ObjectInstance' and r['name']:key=(r['parent'],r['name'])
            else:state='unsupported_owner'
            entry=dict(signal=i,consumer=i in dest,provider=i in sources,passed=False)
            if key:
                entry.update(item_id=key[0],field_path=key[1])
                matches=db.execute("""select id from items where itemid=? and
                    (path=? collate binary or (path is null and ?='')) limit 2""",(key[0],key[1],key[1])).fetchall()
                if not matches:state='not_found'
                elif len(matches)!=1:state='ambiguous'
                else:
                    idx=matches[0][0]
                    check(type(idx) is int and idx>0 and len(db.execute('select id from items where id=? limit 2',
                          (idx,)).fetchall())==1,'invalid archive ID')
                    evidence=field_evidence(db,idx,audit,budget)
                    entry.update(archive_id=idx,evidence=evidence,passed=evidence['passed'])
                    state='passed' if evidence['passed'] else 'failed'
            proofs[i]=dict(entry,state=state)
        return dict(proofs=proofs)
    data=p.archive_read(p.archive_file(snapshot.archive),read)
    check(data['archive_sha256']==snapshot.archive_sha256,'archive changed')
    check(str(data['project_guid']).lower()==project_guid.lower(),'different archive project')
    proofs=data.pop('proofs')
    for consumer in result['consumers']:
        entry=proofs.get(consumer['signal'])
        consumer['observed']=entry['state'] if entry else consumer['status']
    result['snapshot']=dict(data,signals=list(proofs.values()),audit=audit.model_dump(),
                            passed=bool(result['consumers']) and all(x['observed']=='passed' for x in result['consumers']),
                            scope='Stored consumers only. Provider history never replaces the consumer signal. Project identifiers do not prove revision identity.')
    return result

def archive_signals(archive,archive_sha256,ids,audit,collect=None):
    check(1<=len(ids)<=32 and len(set(ids))==len(ids) and all(0<i<2**63 for i in ids),'select 1..32 distinct archive IDs')
    check(0<=audit.end_ms-audit.start_ms<2678400000,'up to 31 days inclusive')
    def read(db):
        has_path=any(c[1].lower()=='path' for c in db.execute('pragma table_info(items)'))
        column='substr(path,1,180)' if has_path else 'null'
        signals=[]
        budget=[500000]
        for key in ids:
            meta=db.execute('select itemid,substr(name,1,180),'+column+' from items where id=? limit 2',(key,)).fetchall()
            check(len(meta)==1 and type(meta[0][0]) is int,'unknown or ambiguous archive ID')
            owner,name,path=meta[0]
            check(all(v is None or type(v) is str for v in (name,path)),'invalid archive label')
            signals.append(dict(archive_id=key,parameter=owner,name=name,field_path=path,
                                **field_evidence(db,key,audit,budget,None if collect is None else collect.setdefault(key,{}))))
        return dict(signals=signals,passed=all(r['passed'] for r in signals),audit=audit.model_dump())
    result=p.archive_read(p.archive_file(archive),read)
    check(result['archive_sha256']==archive_sha256,'archive changed')
    return result

def match_ticks(left,right,skew):
    """Yield only unambiguous mutual nearest samples, without reusing a timestamp."""
    from bisect import bisect_left
    def nearest(t,series):
        i=bisect_left(series,t)
        if i==0:return 0
        if i==len(series):return i-1
        a,b=t-series[i-1],series[i]-t
        if a!=b:return i-1 if a<b else i
    if left and right:
        for i,t in enumerate(left):
            j=nearest(t,right)
            if j is not None and abs(right[j]-t)<=skew and nearest(right[j],left)==i:
                yield t,right[j]

def archive_pair(archive,sha,reference,measured,audit,tolerance,skew,minimum):
    from decimal import Decimal
    check(isfinite(tolerance) and 0<=tolerance<=1e15,'absolute tolerance 0..1e15')
    check(0<=skew<=60000 and 1<=minimum<=250000,'skew 0..60000 ms and minimum 1..250000')
    values={}
    result=archive_signals(archive,sha,[reference,measured],audit,collect=values)
    origin=p.ticks(p.datetime(1970,1,1,tzinfo=p.timezone.utc))
    a,b=values[reference],values[measured]
    check(all(abs(v)<=1e15 for series in (a,b) for v in series.values()),'value outside comparison range')
    limit=Decimal(str(tolerance))
    pairs=outside=exact=0
    maximum=worst=None
    differences=[]
    total=Decimal(0)
    max_offset=0
    for t,u in match_ticks(list(a),list(b),skew*10000):
        diff=Decimal(str(b[u]))-Decimal(str(a[t]))
        error=abs(diff)
        pairs+=1
        exact+=t==u
        max_offset=max(max_offset,abs(t-u))
        total+=error
        if error>limit:outside+=1
        if maximum is None or error>maximum or (error>limit and len(differences)<8):
            row=dict(reference_ms=(t-origin)//10000,measured_ms=(u-origin)//10000,
                     offset_ms=(u-t)/10000,reference=a[t],measured=b[u],delta=float(diff))
            if maximum is None or error>maximum:maximum,worst=error,row
            if error>limit and len(differences)<8:differences.append(row)
    issues=[]
    if pairs<minimum:issues.append('insufficient_pairs')
    if pairs!=len(a) or pairs!=len(b):issues.append('unpaired_samples')
    if not result['passed']:issues.append('archive_quality')
    state='different' if outside else 'inconclusive' if issues else 'within_tolerance'
    result.update(passed=state=='within_tolerance',state=state,issues=issues,complete=not issues,
                  reference=reference,measured=measured,absolute_tolerance=tolerance,max_skew_ms=skew,min_pairs=minimum,
                  pairs=pairs,exact_time_pairs=exact,outside=outside,first_deviations=differences,
                  unpaired_reference=len(a)-pairs,unpaired_measured=len(b)-pairs,
                  observed_skew_ms=max_offset/10000 if pairs else None,worst=worst,
                  mean_absolute_error=float(total/pairs) if pairs else None,
                  scope='Selected unique numeric layer-0 samples only. No interpolation. Agreement does not establish common wiring or continuous coverage.')
    return result

def instance_map(rev,template,ids,instances,archive=None,audit=None):
    if audit is not None:
        check(archive is not None and 0<=audit.end_ms-audit.start_ms<2678400000,
              'audit needs a closed archive and up to 31 days inclusive')
    w.unique(instances,32)
    w.unique(ids,16)
    check(len(ids)*len(instances)<=32,'select up to 32 instance fields')
    snapshot=template_archives(rev,template,ids=ids)
    fields=[r['name'] for r in snapshot['parameters']]
    rows=snapshot['instance_parameters']
    records=None
    checksum=None
    if archive is not None:
        def match(db):
            check(any(x[1].lower()=='path' for x in db.execute('pragma table_info(items)')),'archive lacks field paths')
            matched={}
            for owner in instances:
                for field in fields:
                    found=db.execute('select id from items where itemid=? and path=? collate binary limit 2',(owner,field))
                    keys=[row[0] for row in found]
                    if len(keys)==1:check(p.unambiguous_id(db,keys[0]),'duplicate archive ID')
                    matched[owner,field]=keys
            proof={}
            if audit is not None:
                budget=[500000]
                for key,keys in matched.items():
                    if len(keys)!=1:continue
                    proof[key]=field_evidence(db,keys[0],audit,budget)
            return dict(matches=matched,proof=proof)
        with store.editor_lock():
            current=w.info(w.active(rev))['project_guid']
            saved=p.archive_read(p.archive_file(archive),match)
            check(str(saved['project_guid']).lower()==current.lower(),'different archive project')
            records=saved['matches']
            checksum=saved['archive_sha256']
    result=dict(revision=rev,template_id=template,archive_sha256=checksum,**map_fields(rows,instances,fields,records))
    if audit is not None:
        for x in result['bindings']:
            x['evidence']=saved['proof'][x['instance'],x['field']] if x['state']=='matched' else dict(passed=False,issues=[x['state']])
        result.update(audit=audit.model_dump(),passed=all(x['evidence']['passed'] for x in result['bindings']))
    return result

def template_archive_rows(request,rows,info):
    params={x['id']:x for x in info['template']['parameters']}
    instances=info['instances']
    selected=[(x,params.get(x['id']),info['template']['id']) for x in request]
    check(all(p for _,p,_ in selected),'select template parameters')
    for item in request:
        field=params[item['id']]
        for obj in instances:
            matches=[v for v in obj['parameters'] if v['name']==field['name'] and v['type']==field['type']]
            check(obj['local'] and len(matches)==1,'instance field mismatch')
            selected.append((item,matches[0],obj['id']))
    check(len(rows)==len(selected) and len({row['id'] for row in rows})==len(rows),'unexpected archive row count')
    expanded=[]
    for row,(item,field,owner) in zip(rows,selected):
        check((row['parent'],row['id'],row['name'],row['type'])==(owner,field['id'],field['name'],field['type']),
              'template or instance mismatch')
        if 'enabled' in item:
            check(row['enabled'] is item['expected_enabled'] and row['template']==item['expected_template'],
                  'inconsistent template or instance settings')
        expanded.append(dict(item,id=field['id']))
    return expanded

def template_archives(rev,template,ids=None,targets=None,plan_id=None):
    w.unique([template])
    if targets is not None:
        ids=[x.id for x in targets]
        check(all(x.enabled or x.template is None for x in targets),'disable preserves template')
    w.unique(ids,16)
    read=[dict(id=i) for i in ids]
    request=read if targets is None else [t.model_dump(exclude_none=True) for t in targets]
    with store.editor_lock():
        h=w.active(rev)
        token=m.signature([store.VERSION,'equipment archives',rev,h['files'],template,request]) if targets is not None else None
        if plan_id is not None:check(token==plan_id,'template archive plan mismatch')
        with n.scratch(n.directory(rev),h['files']) as job:
            def run(**kw):return store.invoke(job,'native',dict(job=job,assets=dict(template=template,**kw)))
            info=run()
            check(info['template'] and not info['truncated'] and (len(info['instances'])+1)*len(ids)<=256,
                  'too many archive rows, reduce field count')
            result=run(archives=request)
            expanded=template_archive_rows(request,result['before'],info)
            changes=verify_archives(expanded,result)
            if changes:
                check(run()==info,'equipment or signal drift')
                saved=run(archives=read)
                verify_archives(template_archive_rows(read,saved['before'],info),saved)
                check(saved['after']==result['after'],'template archive mismatch on reopen')
            publish=bool(changes and plan_id is not None)
            if publish:n.publish(job,h['rows'],rev,design_summary=summarize(changes))
            signals=[dict({k:v for k,v in row.items() if k!='links'},tracked_links=len(row['links'])) for row in result['after']]
            labels={item['id']:item['name'] for item in info['instances']}
            for field in signals[len(ids):]:field['owner_name']=labels[field['parent']]
            return dict(revision=job if publish else rev,parent_revision=rev,saved=publish,plan_id=token,verified=True,
                        template_id=template,parameters=signals[:len(ids)],instance_parameters=signals[len(ids):],
                        changes=changes,instances=len(info['instances']),
                        scope='Direct local instances. Static settings only. Sample availability needs a separate Runtime check.')

class NewAlarm(p.Strict):
    source:w.Id
    name:str=Field(min_length=1,max_length=64)
    message:str=Field(min_length=1,max_length=180)
    severity:StrictInt=Field(ge=1,le=10)

def alarm_spec(definitions):
    check(1<=len(definitions)<=24,'select 1..24 alarms')
    seen=set()
    for d in definitions:
        check(re.fullmatch(r'[^\W\d][\w -]*',d.name) and d.name==d.name.strip(),'local alarm name')
        check(d.message==d.message.strip() and not d.message.startswith(('=','+','-','@'))
            and all(c.isprintable() and c not in '{}<>\\' for c in d.message),'plain alarm message')
        check((d.source,d.name.casefold()) not in seen,'duplicate local alarm')
        seen.add((d.source,d.name.casefold()))
    return [d.model_dump() for d in definitions]

def verify_alarms(items,results):
    check(len(items)==len(results),'alarm count')
    rows=[]
    for d,x in zip(items,results):
        a=x['alarm']
        check(type(x['created'])==bool and [v['id'] for v in a['providers']]==[d['source']]
            and a['providers'][0]['parent']==a['owner'] and not a['dynamic_message'] and not a['dynamic_severity']
            and all(a[k]==d[k] for k in ['name','message','severity']),'alarm readback mismatch')
        rows.append(a)
    w.unique([a['id'] for a in rows],24)
    return rows

def alarms(rev,ids=None,definitions=None,plan_id=None):
    editing=definitions is not None
    if not editing:w.unique(ids,48)
    items=alarm_spec(definitions) if editing else None
    with store.editor_lock():
        head=w.active(rev)
        token=m.signature([store.VERSION,'alarm-create',rev,head['files'],items]) if editing else None
        if plan_id is not None:check(token==plan_id,'alarm plan mismatch')
        with n.scratch(n.directory(rev),head['files']) as job:
            def invoke(**args):return store.invoke(job,'native',dict(job=job,alarms=args))
            if not editing:
                rows=invoke(ids=ids)
                check([a['id'] for a in rows]==ids,'alarm read order')
                return dict(revision=rev,alarms=rows)
            results=invoke(definitions=items)
            rows=verify_alarms(items,results)
            created=[x['alarm']['id'] for x in results if x['created']]
            if created:check(rows==invoke(ids=[a['id'] for a in rows]),'alarm reopen mismatch')
            saved=bool(plan_id is not None and created)
            if saved:
                summary=summarize([dict(id=i,kind='alarm',field='create') for i in created])
                n.publish(job,head['rows'],rev,design_summary=summary)
            return dict(revision=job if saved else rev,parent_revision=rev,plan_id=token,
                        results=results,created_count=len(created),saved=saved,verified=True)

class DisplayPatch(p.Strict):
    terminal:w.Id
    current_signal:w.Id
    signal:w.Id

def display_plan(before,patches):
    from collections import Counter
    check(1<=len(patches)<=24 and len({x.terminal for x in patches})==len(patches),'select 1..24 distinct display inputs')
    inputs={}
    for x in patches:
        matches=[a for a in before if a.get('terminal')==x.terminal]
        check(len(matches)==1 and matches[0]['direction']=='display' and
              matches[0]['property'] in ('Designer.Font.Text','Designer.Layer.IsVisible'),'simple display input required')
        row=matches[0]
        check(row['signal']==x.current_signal,'unexpected display source')
        inputs[x.terminal]=row
    def group(x,signal):return inputs[x.terminal]['property'],signal
    check(Counter(group(x,x.current_signal) for x in patches)==Counter(group(x,x.signal) for x in patches),
          'permutation of display sources required per property')
    return [dict(widget=inputs[x.terminal]['widget'],name=inputs[x.terminal]['name'],
                 property=inputs[x.terminal]['property'],**x.model_dump()) for x in patches]

def verify_display_graph(before,after,changes):
    target={x['terminal']:x['signal'] for x in changes if x['signal']!=x['current_signal']}
    def graph(rows,original):
        result=[]
        for row in rows:
            item=dict(row)
            if row.get('terminal') in target and row['direction']=='display':
                item.pop('id')
                item.pop('signal_name')
                for key in ('owner','owner_name','signal_path'):item.pop(key,None)
                if original:item['source']=item['signal']=target[row['terminal']]
            result.append(json.dumps(item,sort_keys=True))
        return sorted(result)
    check(graph(before,True)==graph(after,False),'unexpected connection changes')

def display_swap(rev,screen,patches,read_db,plan_id=None):
    if __package__:from .native_inspect import screen_data
    else:from native_inspect import screen_data
    w.unique([screen])
    w.unique([x.terminal for x in patches],24)
    with store.editor_lock():
        head=w.active(rev)
        request=dict(screen=screen,patches=[x.model_dump() for x in patches])
        token=m.signature([store.VERSION,'display-swap',rev,head['files'],request])
        if plan_id is not None:check(token==plan_id,'display plan mismatch')
        with n.scratch(n.directory(rev),head['files']) as job:
            def read():
                with read_db(next(n.directory(job).glob('*.fdb'))) as q:return screen_data(q,screen)
            def invoke(verify):return store.invoke(job,'native',dict(job=job,displays=dict(request,verify=verify)))
            before=read()
            changes=display_plan(before,patches)
            result=invoke(False)
            check(len(result)==len(changes) and all(all(item[k]==row[k] for k in ('widget','terminal','property','signal'))
                  for item,row in zip(result,changes)),'editor display mismatch')
            modifications=[dict(id=x['widget'],kind='graphic',field='display_source') for x in changes
                           if x['current_signal']!=x['signal']]
            if modifications:check(result==invoke(True),'display reopen mismatch')
            verify_display_graph(before,read(),changes)
            saved=bool(plan_id is not None and modifications)
            if saved:
                grouped={change['id']:change for change in modifications}
                n.publish(job,head['rows'],rev,design_summary=summarize(list(grouped.values())))
            return dict(revision=job if saved else rev,parent_revision=rev,plan_id=token,screen=screen,
                        changes=changes,changed_count=len(modifications),saved=saved,verified=True,
                        commands_preserved=sum(x['direction']=='command' for x in before))

LimitName=Literal['LoLo','Lo','Hi','HiHi']
ScaleField=Literal['LoLo','Lo','Hi','HiHi','LoLoText','LoText','HiText','HiHiText','LoLoPriority','LoPriority','HiPriority','HiHiPriority']
SCALE_FIELDS=('LoLo','Lo','Hi','HiHi','LoLoText','LoText','HiText','HiHiText','LoLoPriority','LoPriority','HiPriority','HiHiPriority')
class ScaleEdit(p.Strict):
    id:w.Id
    expected:dict[ScaleField,StrictInt|StrictFloat|str]=Field(min_length=1,max_length=12)
    values:dict[ScaleField,StrictInt|StrictFloat|str]=Field(min_length=1,max_length=12)

def scale_issues(row):
    if row.get('kind')!='MasterSCADA.Scale.AI':return ['not_analog']
    lo,hi=row['minimum'],row['maximum']
    def number(x):return type(x) in (int,float) and -1e100<=x<=1e100
    if not number(lo) or not number(hi) or lo>=hi:return ['invalid_range']
    result=[]
    previous=None
    for key in ('LoLo','Lo','Hi','HiHi'):
        if not row['enabled'][key]:continue
        v=row['values'][key]
        if not number(v):
            result.append('missing_'+key)
            continue
        if not lo<=v<=hi:result.append('outside_'+key)
        if previous is not None and v<=previous:result.append('order_'+key)
        previous=v
    return result

def scale_prediction(before,edits):
    from copy import deepcopy
    expected=deepcopy(before)
    changes=[]
    jobs=[]
    for row,x in zip(expected,edits,strict=True):
        check(row['id']==x.id and row['editable'],'fixed local REAL scale required')
        check(x.values.keys()==x.expected.keys(),'match expected and proposed keys')
        job=dict(id=x.id)
        for field,v in x.values.items():
            key=field.removesuffix('Text').removesuffix('Priority')
            check(row['enabled'][key] and row['values'][key] is not None,'disabled or missing threshold')
            if field.endswith('Text'):
                group='messages'
                check(type(v)==str and 1<=len(v)<=180 and v==v.strip() and not v.startswith(('=','+','-','@'))
                      and all(c.isprintable() and c not in '{}<>\\\\' for c in v),'plain alarm message')
            elif field.endswith('Priority'):
                group='priorities'
                check(type(v)==int and 1<=v<=1000,'integer priority 1..1000 required')
            else:
                group='values'
                check(type(v) in (int,float) and -1e30<=v<=1e30,'threshold out of bounds')
            old=row[group][key]
            original=x.expected[field]
            check(old==original and (group!='priorities' or type(original)==int),'stale threshold or alarm setting')
            if old!=v:
                changes.append(dict(id=x.id,kind='limits',field=field,before=old,after=v))
                row[group][key]=v
                job.setdefault(group,{})[key]=v
        check(not scale_issues(row),'invalid threshold ordering or range')
        jobs.append(job)
    return expected,changes,jobs

def analog(rev,ids=None,edits=None,plan_id=None):
    editing=edits is not None
    if editing:ids=[x.id for x in edits]
    w.unique(ids,32)
    read=[dict(id=i) for i in ids]
    with store.editor_lock():
        head=w.active(rev)
        token=m.signature([store.VERSION,'analog',rev,head['files'],[x.model_dump() for x in edits]]) if editing else None
        if plan_id is not None:check(editing and token==plan_id,'analog plan mismatch')
        with n.scratch(n.directory(rev),head['files']) as job:
            def invoke(items):
                result=store.invoke(job,'native',dict(job=job,analog=items))
                check([r['id'] for r in result]==ids,'unexpected scale order')
                return result
            rows=invoke(read)
            changes=[]
            if editing:
                expected,changes,jobs=scale_prediction(rows,edits)
                if changes:
                    check(invoke(jobs)==expected,'unexpected scale edit')
                    rows=invoke(read)
                    check(rows==expected,'scale reopen mismatch')
            saved=bool(plan_id is not None and changes)
            if saved:n.publish(job,head['rows'],rev,design_summary=summarize(changes))
            for row in rows:
                row['issues']=scale_issues(row)
                if 'links' in row:row['tracked_links']=len(row.pop('links'))
            expectations=[dict(id=row['id'],type=row['type'],
                thresholds={k:v for k,v in row['values'].items() if row['enabled'][k]},
                active_fields=[k for k,v in row['active_flags'].items() if v and row['enabled'][k]])
                for row in rows if row.get('editable') and not row['issues'] and any(row['enabled'].values())]
            return dict(revision=job if saved else rev,parent_revision=rev,plan_id=token,signals=rows,changes=changes,
                        runtime_expectations=expectations,
                        saved=saved,verified=True)

def prepare_scale_template(source,targets,fields,copy_priorities=False,prefix_messages=False):
    check(1<=len(fields)<=4 and len(set(fields))==len(fields) and set(fields)<={'LoLo','Lo','Hi','HiHi'},
          'select distinct threshold names')
    check(source['editable'] and not scale_issues(source) and all(source['enabled'][key] for key in fields),
          'select enabled thresholds on a fixed source')
    check(type(source['unit'])==str and bool(source['unit'].strip()),'source engineering unit required')
    def settings(row):
        result={k:row['values'][k] for k in fields}
        for k in fields:
            if copy_priorities:
                result[k+'Priority']=row['priorities'][k]
            if prefix_messages:
                result[k+'Text']=row['messages'][k]
        return result
    proposed=settings(source)
    used={}
    reports=[]
    edits=[]
    blocked=False
    for row in targets:
        findings=[]
        if not row['editable']:findings.append('not_editable')
        else:
            if row['type']!=source['type']:findings.append('different_type')
            if row['unit']!=source['unit']:findings.append('different_unit')
            if (row['minimum'],row['maximum'])!=(source['minimum'],source['maximum']):findings.append('different_range')
            if any(not row['enabled'][k] for k in fields):findings.append('disabled')
            if scale_issues(row):findings.append('invalid_target')
        changes=[]
        if not findings:
            desired=dict(proposed)
            if prefix_messages:
                if type(row.get('name'))!=str or not row['name'].strip():findings.append('missing_name')
                for k in fields:
                    text=source['messages'][k]
                    if not isinstance(text,str) or not text.strip():
                        findings.append('missing_message')
                        continue
                    desired[k+'Text']=f"{row['name']} / {text}"
            try:
                edit=ScaleEdit(id=row['id'],expected=settings(row),values=desired)
                predicted,changes,_=scale_prediction([row],[edit])
                if prefix_messages:
                    for key,enabled in row['enabled'].items():
                        if enabled:
                            message=predicted[0]['messages'].get(key)
                            if message:used.setdefault(message.strip().casefold(),[]).append((row['id'],key))
            except (p.ToolError,ValueError):findings.append('invalid_result')
            if changes:edits.append(edit.model_dump())
        if findings:blocked=True
        reports.append(dict(id=row['id'],name=row['name'],changes=changes,issues=findings))
    if prefix_messages:
        for key,enabled in source['enabled'].items():
            text=source['messages'].get(key)
            if enabled and text:used.setdefault(text.strip().casefold(),[]).append((source['id'],key))
        conflicts={i for group in used.values() if len(group)>1 and
                   any(i!=source['id'] and k in fields for i,k in group) for i,_ in group}
        for report in reports:
            if report['id'] in conflicts:
                report['issues'].append('duplicate_message')
                blocked=True
    return dict(source=source['id'],fields=fields,targets=reports,blocked=blocked,
                copy_priorities=copy_priorities,prefix_messages=prefix_messages,
                edits=edits if not blocked else [],unit=source['unit'],
                scope='Enabled thresholds plus selected alarm fields. Flags, hysteresis and archives stay local. Message uniqueness checked within selection only.')

def analog_template(rev,source,targets,fields,copy_priorities=False,prefix_messages=False):
    check(1<=len(targets)<=31,'select 1..31 targets')
    result=analog(rev,ids=[source,*targets])
    origin,*rows=result['signals']
    preview=prepare_scale_template(origin,rows,fields,copy_priorities,prefix_messages)
    return dict(revision=rev,**preview,plan_arguments=dict(expected_revision=rev,edits=preview['edits'])
                if preview['edits'] else None)

def layout_findings(screen,widgets,commands):
    from itertools import combinations
    def size(v):
        return type(v) in (int,float) and isfinite(v)
    def box(row):
        vals=row['values']
        keys=('x','y','width','height')
        if not all(size(vals.get(k)) for k in keys) or min(vals['width'],vals['height'])<=0:return None
        return tuple(vals[k] for k in keys)
    viewport=screen['values']
    bounded=all(size(viewport.get(k)) and viewport[k]>0 for k in ('width','height'))
    findings=[]
    boxes={}
    if not bounded:findings.append(dict(issue='unknown_screen_size',ids=[screen['id']]))
    for wdg in widgets:
        i=wdg['id']
        bounds=box(wdg)
        if bounds is None:
            findings.append(dict(issue='unknown_geometry',ids=[i]))
            continue
        x,y,w,h=bounds
        boxes[i]=bounds
        if bounded:
            distances=dict(left=-x,top=-y,right=x+w-viewport['width'],bottom=y+h-viewport['height'])
            clipped={k:v for k,v in distances.items() if v>0}
            if clipped:findings.append(dict(issue='outside_screen',ids=[i],overflow=clipped))
    for a,b in combinations(sorted(boxes),2):
        x,y,w,h=boxes[a]
        u,v,r,s=boxes[b]
        dx=min(x+w,u+r)-max(x,u)
        dy=min(y+h,v+s)-max(y,v)
        if dx<=0 or dy<=0:continue
        findings.append(dict(issue='command_overlap' if {a,b}&commands else 'overlap',ids=[a,b],
                             width=dx,height=dy,area=dx*dy))
    return findings

def layout_review(rows,commands,batch=None):
    from collections import Counter
    from copy import deepcopy
    screen,*widgets=rows
    check(screen['kind']=='screen' and widgets and all(x['kind'] in ('graphic','trend','journal') and
          len(x['path'])>=3 and x['path'][2]==screen['id'] for x in widgets),'select direct controls of one screen')
    initial=layout_findings(screen,widgets,commands)
    current=deepcopy(rows)
    selection={x['id']:x for x in current}
    if batch:
        for edit in validate(batch)['items']:
            row=selection.get(edit['id'])
            keys=set(edit['fields'])
            check(row and row['kind']==edit['kind'] and keys and keys<={'x','y','width','height'}
                  and keys<=set(row['editable']),'select editable geometry within this selection')
            row['values'].update(edit['fields'])
    after=layout_findings(current[0],current[1:],commands)
    def key(event):return event['issue'],tuple(event['ids'])
    prior={key(x):x for x in initial}
    remaining={key(x) for x in after}
    for record in after:
        old=prior.get(key(record))
        record['status']='new' if old is None else 'unchanged' if old==record else 'changed'
    resolved=[x for x in initial if key(x) not in remaining]
    after.sort(key=lambda x:(x['status']=='unchanged',not bool(set(x['ids'])&commands),x['ids']))
    return dict(screen=screen['id'],selected=len(widgets),command_ids=sorted(commands),
                proposed=batch is not None,clear=not after,before_counts=dict(Counter(x['issue'] for x in initial)),
                counts=dict(Counter(x['issue'] for x in after)),status_counts=dict(Counter(x['status'] for x in after)),
                findings=after[:100],resolved=resolved[:100],resolved_count=len(resolved),
                truncated=len(after)>100 or len(resolved)>100,
                scope='Selected direct controls only. Stored rectangles, no rotation, runtime visibility, stacking or hit testing.')

def grid_preview(rows,commands,count,columns,x,y,gap_x,gap_y):
    check(2<=count<len(rows) and 1<=columns<=count,'select at least two controls and a valid column count')
    check(all(type(v)==int and 0<=v<=16384 for v in (x,y,gap_x,gap_y)),'invalid grid origin or spacing')
    selected=rows[1:count+1]
    widths=[0]*columns
    heights=[0]*((count+columns-1)//columns)
    for i,row in enumerate(selected):
        dims=row['values']
        check(all(type(dims.get(k)) in (int,float) and 0<dims[k]<=16384 for k in ('width','height')),
              'explicit widget size required')
        widths[i%columns]=max(widths[i%columns],dims['width'])
        heights[i//columns]=max(heights[i//columns],dims['height'])
    positions=[]
    changes=[]
    for i,row in enumerate(selected):
        line,col=divmod(i,columns)
        target=dict(x=round(x+sum(widths[:col])+gap_x*col,4),y=round(y+sum(heights[:line])+gap_y*line,4))
        fields={k:v for k,v in target.items() if row['values'].get(k)!=v}
        positions.append(dict(id=row['id'],**target))
        if fields:changes.append(Edit(id=row['id'],kind=row['kind'],fields=fields))
    batch=Batch(items=changes) if changes else None
    review=layout_review(rows,commands,batch)
    return dict(positions=positions,changed=len(changes),review=review,blocked=not review['clear'],
                batch=validate(batch) if batch and review['clear'] else None,
                library_confirmation_required=any(x['scope']=='library' for x in selected))

def review_screen(rev,screen,ids,batch,read_db,grid=None):
    if __package__:from . import native_inspect as inspect
    else:import native_inspect as inspect
    check(1<=len(ids)<=47,'select 1..47 controls')
    w.unique([screen,*ids],48)
    with store.editor_lock():
        h=w.active(rev)
        with n.scratch(n.directory(rev),h['files']) as job:
            with read_db(next(n.directory(job).glob('*.fdb'))) as q:
                routes=inspect.screen_data(q,screen)
            commands={row['widget'] for row in routes if row['direction']=='command' and row['widget'] in ids}
            query=dict(items=[dict(id=i) for i in [screen,*ids]])
            rows=store.invoke(job,'native',dict(job=job,design=query))
            check([row['id'] for row in rows]==[screen,*ids],'selection mismatch')
            if grid is not None:return dict(revision=rev,**grid_preview(detail(rows),commands,**grid))
            return dict(revision=rev,**layout_review(detail(rows),commands,batch))

def pattern_preview(rows,commands,pairs,dx,dy,copy_size):
    check(-16384<=dx<=16384 and -16384<=dy<=16384,'invalid template offset')
    lookup={x['id']:x for x in rows[1:]}
    changes=[]
    for pair in pairs:
        source,target=lookup[pair.template],lookup[pair.candidate]
        check(source['kind']==target['kind']=='graphic' and source.get('template') and
              source['template']==target.get('template'),'select the same graphic prototype')
        geometry=source['values']
        check(all(type(geometry.get(k)) in (int,float) and isfinite(geometry[k]) for k in ('x','y','width','height'))
              and min(geometry['width'],geometry['height'])>0,'fixed source geometry required')
        fields=dict(x=geometry['x']+dx,y=geometry['y']+dy)
        if copy_size:fields.update(width=geometry['width'],height=geometry['height'])
        delta={k:v for k,v in fields.items() if target['values'].get(k)!=v}
        if delta:changes.append(Edit(id=target['id'],kind='graphic',fields=delta))
    batch=Batch(items=changes) if changes else None
    review=layout_review(rows,commands,batch)
    return dict(changed=len(changes),review=review,blocked=not review['clear'],
        batch=validate(batch) if batch and review['clear'] else None,
        library_confirmation_required=any(lookup[p.candidate]['scope']=='library' for p in pairs))

def screen_pattern(rev,screen,template_owner,candidate_owner,pairs,dx,dy,copy_size,neighbors,read_db):
    if __package__:from . import native_inspect as inspect
    else:import native_inspect as inspect
    check(1<=len(pairs)<=23,'select 1..23 pairs')
    ids=[x.template for x in pairs]+[x.candidate for x in pairs]+neighbors
    w.unique([screen,*ids],48)
    w.unique([template_owner,candidate_owner])
    with store.editor_lock():
        head=w.active(rev)
        with n.scratch(n.directory(rev),head['files']) as job:
            with read_db(next(n.directory(job).glob('*.fdb'))) as q:
                wires=inspect.screen_data(q,screen)
            routes=inspect.compare_routes(wires,wires,template_owner,candidate_owner,pairs)
            check(routes['passed'] and not any(x['direction'] in ('broken','ambiguous') for x in wires),
                  'unverified routes, check native_screen_template_check')
            commands={x['widget'] for x in wires if x['direction']=='command' and x['widget'] in ids}
            query=dict(items=[dict(id=i) for i in [screen,*ids]])
            rows=store.invoke(job,'native',dict(job=job,design=query))
            check([row['id'] for row in rows]==[screen,*ids],'unexpected widget order')
            return dict(revision=rev,matched_routes=routes['matched'],
                        **pattern_preview(detail(rows),commands,pairs,dx,dy,copy_size))
