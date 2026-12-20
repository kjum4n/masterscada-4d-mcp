"""Read only an independent schema-14 event snapshot. Never request operator metadata."""
from math import isfinite
from typing import Literal
from pydantic import Field,StrictInt,StrictFloat
if __package__:from . import periods as p
else:import periods as p
check=p.check
ORIGIN=p.ticks(p.datetime(1970,1,1,tzinfo=p.timezone.utc))

def overview(data=None,events_key=None):
    """No operator details, values, event texts or project files. Bounds use physical records."""
    check(data is not None or events_key is not None,'supply a data or event archive key')
    if data is not None and events_key is not None:check(data.casefold()!=events_key.casefold(),'select two different copies')
    def scan(db,event):
        if event:
            n,a,b,untyped,raised,cleared=db.execute("""select count(*),min(Time),max(Time),
                count(case when typeof(Time)!='integer' then 1 end),count(case when UpdateType=1 then 1 end),
                count(case when UpdateType=2 then 1 end) from events_recs""").fetchone()
            details=dict(activated=raised,cleared=cleared,other=n-raised-cleared,
                         alarm_entries=db.execute('select count(*) from events_alarms').fetchone()[0],
                         skipped=db.execute('select count(*) from skipped_events_intervals').fetchone()[0])
        else:
            n,a,b,untyped,good,stops=db.execute("""select count(*),min(source_time),max(source_time),
                count(case when typeof(source_time)!='integer' then 1 end),
                count(case when typeof(status_code)='integer' and status_code=0 then 1 end),
                count(case when status_code=0x00A80000 then 1 end) from data_raw where layer=0""").fetchone()
            details=dict(status_zero=good,shutdown_markers=stops,remaining_statuses=n-good-stops,
                         items=db.execute('select count(*) from items').fetchone()[0],
                         skipped=db.execute('select count(*) from skipped_data_regions where layer=0').fetchone()[0],
                         field_paths=any(c[1].lower()=='path' for c in db.execute('pragma table_info(items)')))
        check(not untyped and (not n or ORIGIN<=a<=b<ORIGIN+253402300800000*10000),'unexpected archive time')
        return dict(records=n,first_tick=a,last_tick=b,**details)
    def bounds(a,b):
        if a is None or a>b:return None
        return dict(start=utc(a),last=utc(b),start_ms=millis(a),stop_ms=millis(b)+1,span_ms=(b-a)/10000)
    results={}
    ranges=[]
    identities=[]
    for key,name,event in [(data,'data',False),(events_key,'events',True)]:
        if key is None:continue
        row=p.archive_read(p.archive_file(key),lambda db:scan(db,event),events=event)
        a,b=row.pop('first_tick'),row.pop('last_tick')
        identities.append(str(row.pop('project_guid')).strip().casefold())
        if a is not None:ranges.append((a,b))
        results[name]=dict(archive=key,window=bounds(a,b),**row)
    state='single'
    common=None
    if len(identities)==2:
        if not all(identities) or identities[0]!=identities[1]:state='different_projects'
        elif len(ranges)!=2:state='empty'
        else:
            common=bounds(max(x[0] for x in ranges),min(x[1] for x in ranges))
            state='overlap' if common else 'disjoint'
    return dict(**results,pair_state=state,intersection=common,
                scope='Layer 0 data and all journal rows. Bounds include bad quality. stop_ms is exclusive. Overlap of record ranges does not establish continuous data, matching revisions or a common run.')

class Selection(p.Strict):
    start_ms:StrictInt|None=Field(default=None,ge=0,lt=253402300800000)
    stop_ms:StrictInt|None=Field(default=None,gt=0,le=253402300800000)
    item_ids:list[StrictInt]=Field(default_factory=list,max_length=32)
    min_severity:StrictInt=Field(default=0,ge=0,le=65535)
    max_severity:StrictInt=Field(default=65535,ge=0,le=65535)
    contains:str=Field(default='',max_length=96)

def validate(q):
    check(q.min_severity<=q.max_severity,'invalid event severity interval')
    check(q.contains.isprintable() and q.contains==q.contains.strip(),'invalid event message filter')
    check(len(q.item_ids)==len(set(q.item_ids)) and all(0<i<2**63 for i in q.item_ids),'distinct positive event item IDs required')
    check((q.start_ms is None and q.stop_ms is None) or
          (q.start_ms is not None and q.stop_ms is not None and q.start_ms<q.stop_ms),'supply both start and exclusive stop')
    return ORIGIN+10000*(q.start_ms or 0),ORIGIN+10000*(q.stop_ms or 253402300800000)

def millis(t):return (t-ORIGIN)//10000
def utc(t):return p.stamp(t,p.timezone.utc)

def events(db,q,span,mode,offset,limit):
    lo,hi=span
    args=[lo,hi,q.min_severity,q.max_severity]
    where=['r.Time>=?','r.Time<?','r.Severity between ? and ?']
    if q.item_ids:
        where.append('a.ItemId in ('+','.join('?' for _ in q.item_ids)+')')
        args.extend(q.item_ids)
    if q.contains:
        where.append('instr(r.Message,?)>0')
        args.append(q.contains)
    if mode!='any':
        where.append({'activated':'r.UpdateType=1','cleared':'r.UpdateType=2','other':'r.UpdateType not in (1,2)',
                      'cycles':'r.UpdateType in (1,2)'}[mode])
    sql="""select r.RecId,r.ArchiveAlarmId,a.ItemId,r.Time,r.ActiveTime,r.InActiveTime,r.UpdateType,
           r.Severity,r.Message,r.Acked from events_recs r left join events_alarms a
           on a.ArchiveAlarmId=r.ArchiveAlarmId where """+' and '.join(where)+' order by r.Time desc,r.RecId desc limit ? offset ?'
    rows=[]
    more=False
    check(not db.execute('select 1 from events_alarms group by ArchiveAlarmId having count(*)>1 limit 1').fetchone(),
          'ambiguous event alarm catalog')
    for rec,alarm,item,t,on,off,op,sev,msg,acked in db.execute(sql,(*args,limit+1,offset)):
        if len(rows)==limit:
            more=True
            break
        check(all(type(v) is int for v in (rec,alarm,t,op,sev)) and lo<=t<hi and
              (item is None or type(item) is int) and type(msg) is str and len(msg)<=4096 and
              all(x is None or type(x) is int for x in (on,off)) and acked in (0,1,None),'invalid event fields')
        rows.append((rec,alarm,item,t,on,off,op,sev,msg,acked))
    skipped=bool(db.execute('select 1 from skipped_events_intervals where t_begin<? and t_end>=? limit 1',(hi,lo)).fetchone())
    return rows,more,skipped

def journal(key,selection=None,event='any',archive_sha256=None,offset=0,limit=50):
    q=selection or Selection()
    span=validate(q)
    check(event in ('any','activated','cleared','other'),'invalid event type')
    check(0<=offset<=1000000 and 1<=limit<=100,'invalid event page')
    check(not offset or archive_sha256,'pin subsequent pages with archive_sha256')
    def read(db):
        rows,more,skipped=events(db,q,span,event,offset,limit)
        out=[]
        for rec,alarm,item,t,on,off,op,sev,msg,acked in rows:
            start=on if on and ORIGIN<=on<=t else None
            duration=(t-start)/10000 if op==2 and start and off==t else None
            out.append(dict(record_id=rec,archive_alarm=alarm,item_id=item,event_ms=millis(t),timestamp=utc(t),
                            event={1:'activated',2:'cleared'}.get(op,'other'),update_type=op,severity=sev,
                            message=msg[:256],message_truncated=len(msg)>256,active_since=utc(start) if start else None,
                            duration_ms=duration,archived_acked=bool(acked) if acked is not None else None))
        return dict(rows=out,offset=offset,next_offset=offset+limit if more else None,skipped_intervals=skipped,
                    scope='Closed event archive. Stored acknowledgment flag, no inference of current activity.')
    result=p.archive_read(p.archive_file(key),read,events=True)
    check(archive_sha256 is None or archive_sha256==result['archive_sha256'],'event archive changed')
    return result

def read_neighbor(db,key,t,radius,position):
    # Include ties, but never select one of two samples at the same instant.
    low,high,order={'before':(t-radius,t-1,'desc'),'exact':(t,t,'asc'),'after':(t+1,t+radius,'asc')}[position]
    found=db.execute("""select source_time,value,status_code from data_raw
        where layer=0 and archive_itemid=? and source_time between ? and ? order by source_time """+
        order+' limit 2',(key,low,high)).fetchall()
    if not found:return None
    when,x,code=found[0]
    check(type(when) is int and low<=when<=high,'invalid sample time')
    skipped=bool(db.execute("""select 1 from skipped_data_regions where archive_itemid=? and layer=0
                            and t_start<=? and t_end>=? limit 1""",(key,max(when,t),min(when,t))).fetchone())
    duplicate=len(found)>1 and found[1][0]==when
    if duplicate:x=code=None
    valid=type(x) in (float,int) and isfinite(x)
    if type(code) is not int:code=None
    return dict(offset_ms=(when-t)/10000,value=x if valid else None,quality_code=code,
                duplicate=duplicate,skipped=skipped,shutdown=code==0x00A80000,
                usable=valid and code==0 and not skipped and not duplicate)

def context(events_key,events_sha256,records,data_key,data_sha256,ids,radius_ms):
    for keys in (records,ids):
        check(1<=len(keys)<=8 and len(set(keys))==len(keys) and all(0<x<2**63 for x in keys),'select 1..8 distinct positive IDs')
    check(1<=radius_ms<=600000 and events_key.casefold()!=data_key.casefold(),'invalid snapshot pair or radius')
    def selected(db):
        result=[]
        for rid in records:
            rows=db.execute('select Time,UpdateType,ArchiveAlarmId from events_recs where RecId=? limit 2',(rid,)).fetchall()
            check(len(rows)==1,'unknown or duplicate event record')
            t,op,alarm=rows[0]
            check(all(type(x) is int for x in (t,op,alarm)) and t>=ORIGIN,'invalid event metadata')
            gap=bool(db.execute('select 1 from skipped_events_intervals where t_begin<=? and t_end>=? limit 1',(t,t)).fetchone())
            result.append((rid,t,op,alarm,gap))
        return dict(selected=result)
    event=p.archive_read(p.archive_file(events_key),selected,events=True)
    check(event['archive_sha256']==events_sha256,'event archive changed')
    def read(db):
        for key in ids:
            check(len(db.execute('select id from items where id=? limit 2',(key,)).fetchall())==1,
                  'unknown or duplicate archive ID')
        result=[]
        for rid,t,op,alarm,gap in event['selected']:
            series=[]
            for key in ids:
                values={k:read_neighbor(db,key,t,radius_ms*10000,k) for k in ('before','exact','after')}
                series.append(dict(archive_id=key,**values))
            result.append(dict(record_id=rid,archive_alarm=alarm,timestamp=utc(t),event_ms=millis(t),
                               update_type=op,event_in_skipped_interval=gap,signals=series))
        return dict(records=result)
    data=p.archive_read(p.archive_file(data_key),read)
    check(data['archive_sha256']==data_sha256,'data archive changed')
    check(str(event['project_guid']).lower()==str(data['project_guid']).lower(),'different archive projects')
    return dict(data,event_archive_sha256=events_sha256,radius_ms=radius_ms,
                scope='Exact tick offsets without interpolation. Matching project identifiers do not prove a common run or causality.')

class ThresholdRule(p.Strict):
    archive_alarm:StrictInt=Field(gt=0,lt=2**63)
    archive_id:StrictInt=Field(gt=0,lt=2**63)
    direction:Literal['high','low']
    threshold:StrictFloat=Field(ge=-1e15,le=1e15)
    hysteresis:StrictFloat=Field(default=0.0,ge=0,le=1e15)
    max_gap_ms:StrictInt=Field(ge=1,le=600000)
    radius_ms:StrictInt=Field(ge=1,le=600000)

def threshold_edges(rows,gaps,t,op,rule):
    from itertools import groupby
    sign=1 if rule.direction=='high' else -1
    state=None
    previous=None
    edges=[]
    broken=usable=pairs=0
    for when,group in groupby(rows,key=lambda x:x[0]):
        check(type(when) is int,'invalid archive timestamp')
        items=list(group)
        _,x,code=items[0]
        if len(items)!=1 or type(code) is not int or code!=0 or type(x) not in (float,int) or not isfinite(x):
            broken+=1
            previous=state=None
            continue
        usable+=1
        if previous is not None:
            if when-previous[0]>rule.max_gap_ms*10000 or any(a<=when and b>=previous[0] for a,b in gaps):
                broken+=1
                state=None
            else:pairs+=1
        distance=sign*(x-rule.threshold)
        current=True if distance>=0 else False if distance < -rule.hysteresis else state
        if state is not None and current!=state and current==(op==1):
            edges.append(dict(before=previous[1],after=x,from_ms=(previous[0]-t)/10000,to_ms=(when-t)/10000))
        state=current
        previous=when,x
    status='multiple' if len(edges)>1 else 'observed' if edges else 'incomplete' if broken or not pairs else 'not_observed'
    return dict(status=status,candidates=len(edges),intervals=edges,usable=usable,breaks=broken)

def thresholds(events_key,events_sha256,records,data_key,data_sha256,rule):
    check(1<=len(records)<=32 and len(set(records))==len(records) and all(0<x<2**63 for x in records),
          'select 1..32 distinct positive record IDs')
    check(events_key.casefold()!=data_key.casefold(),'expected two archive keys')
    span=rule.radius_ms*10000
    def selected(db):
        rows=[]
        for rid in records:
            found=db.execute('select Time,UpdateType,ArchiveAlarmId from events_recs where RecId=? limit 2',(rid,)).fetchall()
            check(len(found)==1,'unknown or duplicate event record')
            t,op,alarm=found[0]
            check(all(type(x) is int for x in (t,op,alarm)) and ORIGIN<=t<2**63-span and op in (1,2)
                  and alarm==rule.archive_alarm,'select transitions for the specified archive alarm')
            gap=bool(db.execute('select 1 from skipped_events_intervals where t_begin<=? and t_end>=? limit 1',(t,t)).fetchone())
            rows.append((rid,t,op,gap))
        return dict(selected=rows)
    event=p.archive_read(p.archive_file(events_key),selected,events=True)
    check(event['archive_sha256']==events_sha256,'event archive changed')
    def read(db):
        key=rule.archive_id
        check(len(db.execute('select id from items where id=? limit 2',(key,)).fetchall())==1,'unknown or duplicate archive ID')
        result=[]
        used={}
        for rid,t,op,gap in event['selected']:
            args=(key,t-span,t+span)
            rows=db.execute("""select source_time,value,status_code from data_raw where layer=0 and archive_itemid=?
                               and source_time between ? and ? order by source_time limit 4097""",args).fetchall()
            gaps=db.execute("""select t_start,t_end from skipped_data_regions where layer=0 and archive_itemid=?
                               and t_end>=? and t_start<=? limit 101""",args).fetchall()
            check(len(rows)<=4096 and len(gaps)<=100 and all(type(a) is type(b) is int and a<=b for a,b in gaps),
                  'invalid regions or too many samples, reduce radius')
            finding=threshold_edges(rows,gaps,t,op,rule)
            if gap:finding['status']='event_gap'
            for edge in finding['intervals']:
                used.setdefault((op,t+round(edge['to_ms']*10000)),[]).append(finding)
            finding['intervals']=finding['intervals'][:8]
            finding.update(record_id=rid,event=utc(t),transition='activation' if op==1 else 'clear')
            result.append(finding)
        for matches in used.values():
            if len(matches)>1:
                for finding in matches:
                    if finding['status']=='observed':finding['status']='shared'
        return dict(records=result,observed=sum(r['status']=='observed' for r in result))
    data=p.archive_read(p.archive_file(data_key),read)
    check(data['archive_sha256']==data_sha256,'data archive changed')
    check(str(event['project_guid']).lower()==str(data['project_guid']).lower(),'different archive projects')
    return dict(data,event_archive_sha256=events_sha256,rule=rule.model_dump(),
                scope='Transitions observed between archived samples in the selected neighborhood. Only supplied records checked. No interpolation or causal inference.')

def pair(rows,skipped):
    buckets={}
    issues=dict(missing_key=0,ambiguous=0,missing_activation=0,missing_clear=0)
    for rec,alarm,item,t,on,off,op,sev,msg,acked in rows:
        if not (item and item>0 and alarm>0 and on and ORIGIN<=on<=t and
                ((op==1 and on==t) or (op==2 and off==t))):
            issues['missing_key']+=1
            continue
        buckets.setdefault((item,alarm,on,sev,msg),{1:[],2:[]})[op].append((rec,t))
    pairs=[]
    times={}
    for (item,alarm,on,sev,msg),both in buckets.items():
        a,b=both[1],both[2]
        if len(a)>1 or len(b)>1:issues['ambiguous']+=len(a)+len(b)
        elif not a:issues['missing_activation']+=1
        elif not b:issues['missing_clear']+=1
        else:
            end=b[0][1]
            times[on]=times.get(on,0)+1
            times[end]=times.get(end,0)-1
            pairs.append(dict(item_id=item,archive_alarm=alarm,activation_id=a[0][0],clear_id=b[0][0],
                              activated=utc(on),cleared=utc(end),duration_ms=(end-on)/10000,
                              severity=sev,message=msg[:256],message_truncated=len(msg)>256))
    last=depth=peak=union=overlap=0
    for t,delta in sorted(times.items()):
        if depth:union+=t-last
        if depth>1:overlap+=t-last
        depth+=delta
        peak=max(depth,peak)
        last=t
    return dict(paired_count=len(pairs),cycles=pairs[:100],cycles_truncated=len(pairs)>100,
                partial=bool(skipped or any(issues.values())),skipped_intervals=skipped,unpaired_rows=issues,
                peak_concurrent=peak,any_active_ms=union/10000,overlap_ms=overlap/10000,
                scope='Only matched transitions inside the selection. Concurrent alarms may belong to one object.')

class RepeatRule(p.Strict):
    interval_ms:StrictInt=Field(ge=1,le=86400000)
    min_count:StrictInt=Field(default=3,ge=2,le=5000)

def alarm_report(key,digest,period,selection=None,repeat_rule=None):
    if __package__:from . import matrix
    else:import matrix
    q=selection or Selection()
    check(q.start_ms is None and q.stop_ms is None,'use only the calendar period for this report')
    validate(q)
    a,b=p.bounds(period)
    def read(db):
        rows,more,skipped=events(db,q,(p.ticks(a),p.ticks(b)),'cycles',0,5000)
        check(not more,'select up to 5000 transitions')
        def totals(part):
            out=pair(part,False)
            active=sum(r[6]==1 for r in part)
            return dict(activated=active,cleared=len(part)-active,paired=out['paired_count'],
                        unmatched=len(part)-2*out['paired_count'],active_ms=out['any_active_ms'],
                        overlap_ms=out['overlap_ms'],peak=out['peak_concurrent'])
        groups={}
        for row in rows:
            rec,alarm,item,t,on,off,op,sev,msg,acked=row
            groups.setdefault((item,alarm,sev,msg),[]).append(row)
        check(len(groups)<=200,'narrow to 200 alarm groups')
        details=[]
        for (item,alarm,sev,msg),part in groups.items():
            details.append(dict(item_id=item,archive_alarm=alarm,severity=sev,message=msg[:256],
                                message_truncated=len(msg)>256,**totals(part)))
        details.sort(key=lambda x:(-x['activated'],-x['severity'],x['archive_alarm'],x['message']))
        summary=totals(rows)
        view=dict(start=a.isoformat(),stop_exclusive=b.isoformat(),kind=period.kind,
                    transitions=len(rows),skipped_intervals=skipped,partial=skipped or summary['unmatched']>0,
                    totals=summary,groups=details)
        if repeat_rule:
            view["repeats"]=repeat_stats(rows,skipped,repeat_rule.interval_ms,repeat_rule.min_count,200)
            view["partial"]|=view["repeats"]["partial"]
        return view
    result=p.archive_read(p.archive_file(key),read,events=True)
    check(result['archive_sha256']==digest,'event archive changed')
    result['report_id']=matrix.signature([p.store.VERSION,'alarm report',key,digest,period.model_dump(),q.model_dump(),result])
    return result

def alarm_pages(report,fmt):
    title='Аварии за '+dict(shift='смену',day='сутки',month='месяц')[report['kind']]
    header=['Авария','Приоритет','Возникло','Снято','Пар','Без пары','Активно, мс']
    total=report['totals']
    def line(label,x):
        return [label,x.get('severity'),x['activated'],x['cleared'],x['paired'],x['unmatched'],x['active_ms']]
    def label(row):
        clean=''.join(c if c.isprintable() else ' ' for c in row['message']).strip()
        name=clean[:29]+'…' if len(clean)>30 else clean
        return f"№{row['archive_alarm']}  {name}"
    pages=[]
    groups=report['groups']
    for i in range(0,max(1,len(groups)),20):
        rows=[('machine',line(label(g),g)) for g in groups[i:i+20]]
        rows.append(('total',line('Весь период',total)))
        notes=['Длительность учитывает только полные пары. Перекрытия в общем итоге считаются один раз.',
               'Номер относится к архиву. Длинные сообщения сокращены. Время тревог не определяет простой.']
        pages.append((f'Аварии {len(pages)+1}',title,header,rows,notes))
    if 'repeats' in report:
        stats=report['repeats']
        window=stats['interval_ms']
        threshold=stats['min_count']
        series=stats['groups']
        for i in range(0,max(1,len(series)),20):
            rows=[]
            for g in series[i:i+20]:
                text=''.join(c if c.isprintable() else ' ' for c in g['message']).strip()
                caption=text[:25]+'…' if len(text)>26 else text
                rows.append(('group' if g['threshold_reached'] else 'machine',
                             [caption,str(g['item_id']),g['severity'],g['activation_count'],g['peak_in_interval'],
                              'Да' if g['threshold_reached'] else 'Нет',g['shortest_return_ms']]))
            if not rows:rows=[('machine',['Нет подходящих активаций']+[None]*6)]
            notes=[f"Достигли порога {stats['groups_over_threshold']} из {len(series)} групп. Неоднозначных записей — {stats['ambiguous_rows']}. Без ключа — {stats['invalid_rows']}.",
                   'Группа определяется ID объекта, приоритетом и полным текстом. Пауза отсчитывается от снятия до новой активации.',
                   'Пик учитывает уникальные активации в скользящем окне. Прочерк означает, что пауза не установлена.']
            pages.append((f'Повторы {1+i//20}',f'Повторы · минимум {threshold} за {window} мс',
                          ['Сообщение','ID объекта','Приоритет','Активации','Пик','Порог достигнут','Мин. пауза, мс'],rows,notes))
    warn='Неполные данные' if report['partial'] else 'Все переходы сопоставлены' if groups else 'Нет переходов за период'
    if report['skipped_intervals']:warn+='  ·  Есть пропуски в архиве'
    a,b=(p.datetime.fromisoformat(report[k]) for k in ('start','stop_exclusive'))
    span=a.strftime('%d.%m.%Y %H:%M')+'  —  '+b.strftime('%d.%m.%Y %H:%M')+'   UTC'+report['start'][-6:]
    return dict(format=fmt,title=title,static_pages=pages,period=span+'   (конец исключён)',
                source=f"Пик одновременных тревог  {total['peak']}     Пересечение  {total['overlap_ms']:.4f} мс     SHA256  {report['archive_sha256'][:16]}",
                warning=warn+f"     Записей без пары  {total['unmatched']}")

def alarm_export(key,digest,period,selection,report_id,fmt,repeat_rule=None):
    if __package__:from . import matrix_files
    else:import matrix_files
    with p.store.editor_lock():
        result=alarm_report(key,digest,period,selection,repeat_rule)
        check(result['report_id']==report_id,'event report changed')
        files=matrix_files.create(alarm_pages(result,fmt))
        return dict(report_id=report_id,archive_sha256=digest,partial=result['partial'],totals=result['totals'],
                    files={kind:p.write_artifact('proofs',kind,data) for kind,data in files.items()})

def repeat_stats(rows,skipped,interval_ms,min_count,limit):
    from collections import defaultdict
    groups=defaultdict(lambda:defaultdict(list))
    ends=defaultdict(list)
    invalid=0
    for rec,alarm,item,t,on,off,op,sev,msg,_ in rows:
        if not (item and item>0 and alarm>0 and on and ORIGIN<=on<=t and
                ((op==1 and on==t) or (op==2 and off==t))):
            invalid+=1
            continue
        group=(item,sev,msg)
        if op==1:groups[group][on].append((rec,alarm))
        else:ends[group,alarm,on].append((rec,t))
    result=[]
    duplicates=0
    for group,buckets in groups.items():
        item,sev,msg=group
        times=sorted(buckets)
        valid=[]
        peak=left=ambiguous=observed=0
        first=last=shortest=previous=None
        for t in times:
            if len(buckets[t])!=1:
                ambiguous+=len(buckets[t])
                previous=None
                continue
            rec,alarm=buckets[t][0]
            valid.append((t,rec))
            while t-valid[left][0]>interval_ms*10000:left+=1
            if len(valid)-left>peak:
                peak=len(valid)-left
                first=valid[left]
                last=valid[-1]
            if previous is not None:
                clears=ends[group,previous[1],previous[0]]
                if len(clears)==1 and clears[0][1]<=t:
                    gap=t-clears[0][1]
                    shortest=gap if shortest is None else min(shortest,gap)
                    observed+=1
            previous=(t,alarm)
        duplicates+=ambiguous
        result.append(dict(item_id=item,severity=sev,message=msg[:256],message_truncated=len(msg)>256,
                           activation_count=len(valid),ambiguous_rows=ambiguous,peak_in_interval=peak,
                           threshold_reached=peak>=min_count,peak_start=utc(first[0]) if first else None,
                           peak_end=utc(last[0]) if last else None,
                           peak_boundary_ids=[first[1],last[1]] if first else [],
                           observed_reactivations=observed,shortest_return_ms=shortest/10000 if observed else None))
    result.sort(key=lambda g:(-g['peak_in_interval'],-g['activation_count'],g['item_id'],-g['severity']))
    return dict(groups=result[:limit],groups_truncated=len(result)>limit,total_groups=len(result),
                groups_over_threshold=sum(g['threshold_reached'] for g in result),
                interval_ms=interval_ms,min_count=min_count,invalid_rows=invalid,ambiguous_rows=duplicates,
                partial=bool(skipped or duplicates or invalid),skipped_intervals=skipped,
                scope='Peak unique activation times per item, full message and severity. Inclusive rolling window. Return gaps require a matching clear. Skips may hide other transitions. No inference of current activity.')

def repeats(key,digest,interval_ms,min_count,selection=None):
    check(1<=interval_ms<=86400000 and 2<=min_count<=5000,'expected interval 1..86400000 ms and threshold 2..5000')
    q=selection or Selection()
    span=validate(q)
    def read(db):
        rows,more,skipped=events(db,q,span,'cycles',0,5000)
        check(not more,'select up to 5000 transitions')
        return repeat_stats(rows,skipped,interval_ms,min_count,50)
    result=p.archive_read(p.archive_file(key),read,events=True)
    check(result['archive_sha256']==digest,'event archive changed')
    return result

def cycles(key,archive_sha256,selection=None):
    q=selection or Selection()
    span=validate(q)
    def read(db):
        rows,more,skipped=events(db,q,span,'cycles',0,5000)
        check(not more,'select up to 5000 transitions')
        return pair(rows,skipped)
    result=p.archive_read(p.archive_file(key),read,events=True)
    check(result['archive_sha256']==archive_sha256,'event archive changed')
    return result
