"""Duty totals from a pinned, closed schema 6 archive. No extrapolation."""
from itertools import groupby
from math import isfinite
from typing import Literal
from pydantic import Field,StrictBool,StrictInt
if __package__:from . import periods as p
else:import periods as p
check=p.check
MS=p.TICKS//1000

class Channel(p.Strict):
    archive_id:StrictInt=Field(gt=0,lt=2**63)
    label:str=Field(min_length=1,max_length=40)
    active_high:StrictBool=True
    max_gap_ms:StrictInt=Field(ge=1,le=86400000)
    short_ms:StrictInt|None=Field(default=None,ge=1,le=86400000)

def samples(db,ch,start,end,budget,stats,*,rate=False):
    key=ch.archive_id
    # Include observations just outside the shift for edge detection and clipping.
    lo,hi=start-ch.max_gap_ms*MS,end+ch.max_gap_ms*MS
    raw=db.execute("""select source_time,value,status_code from data_raw where layer=0 and archive_itemid=?
                     and source_time between ? and ? order by source_time limit ?""",(key,lo,hi,budget[0]+1))
    for t,group in groupby(raw,key=lambda row:row[0]):
        check(type(t) is int and lo<=t<=hi,'invalid archive time')
        n=0
        for _,value,status in group:
            budget[0]-=1
            check(budget[0]>=0,'maximum 500000 records including boundary context')
            n+=1
        stats['read']+=n
        if start<=t<end:stats['inside']+=n
        state=None
        if n>1:stats['duplicate_records']+=n
        elif type(status) is int and status==0x00A80000:stats['shutdowns']+=1
        elif type(status) is not int or status!=0:stats['bad_quality']+=1
        elif rate:
            if type(value) in (float,int) and isfinite(value) and abs(value)<=1e15:state=value
            else:stats['invalid_rate']+=1
        elif type(value) not in (int,float) or value not in (0,1):stats['non_binary']+=1
        else:state=bool(value)==ch.active_high
        yield t,state

def metadata(db,ch,start,end):
    key=ch.archive_id
    meta=db.execute('select itemid from items where id=? limit 2',(key,)).fetchall()
    check(len(meta)==1 and type(meta[0][0]) is int,'unknown or ambiguous archive ID')
    gaps=db.execute("""select t_start,t_end from skipped_data_regions where layer=0 and archive_itemid=?
                       and t_start<=? and t_end>=? order by t_start limit 1001""",
                    (key,end+ch.max_gap_ms*MS,start-ch.max_gap_ms*MS)).fetchall()
    check(len(gaps)<=1000 and all(type(a) is type(b) is int and a<=b for a,b in gaps),'invalid skipped regions')
    stats=dict(read=0,inside=0,duplicate_records=0,shutdowns=0,bad_quality=0,non_binary=0,skipped_regions=len(gaps))
    return meta,gaps,stats

def measure(db,ch,start,end,zone,budget):
    meta,gaps,stats=metadata(db,ch,start,end)
    elapsed=[0,0]
    last=on=None
    starts=stops=completed=short=idx=0
    shortest=longest=None
    examples=[]
    for t,state in samples(db,ch,start,end,budget,stats):
        prev=last
        last=(t,state)
        if prev is None or t<start:continue
        a,x=prev
        if a>=end:continue
        while idx<len(gaps) and gaps[idx][1]<a:idx+=1
        if x is None or state is None or t-a>ch.max_gap_ms*MS or (idx<len(gaps) and gaps[idx][0]<=t):
            on=None
            continue
        elapsed[int(x)]+=min(end,t)-max(start,a)
        if x==state or t>=end:continue
        if state:
            starts+=1
            on=t
        else:
            stops+=1
            if on is not None:
                duration=t-on
                completed+=1
                shortest=min(shortest,duration) if shortest is not None else duration
                longest=max(longest or 0,duration)
                if ch.short_ms is not None and duration<ch.short_ms*MS:
                    short+=1
                    if len(examples)<8:
                        examples.append(dict(start=p.stamp(on,zone),stop=p.stamp(t,zone),duration_ms=duration/MS))
            on=None
    covered=sum(elapsed)
    missing=end-start-covered
    check(missing>=0,'invalid coverage')
    return dict(**ch.model_dump(),parameter=meta[0][0],context=stats,complete=not missing,
                active_ms=elapsed[1]/MS if covered else None,inactive_ms=elapsed[0]/MS if covered else None,
                unknown_ms=missing/MS,covered_ms=covered/MS,active_hours=elapsed[1]/p.TICKS/3600 if covered else None,
                starts=starts,stops=stops,completed=completed,
                shortest_ms=shortest/MS if completed else None,longest_ms=longest/MS if completed else None,
                short_cycles=short if ch.short_ms is not None else None,short_examples=examples)

def review(key,digest,period,channels):
    check(1<=len(channels)<=16,'select 1..16 binary channels')
    check(len({c.archive_id for c in channels})==len({c.label.casefold() for c in channels})==len(channels),
          'expected unique channel IDs and labels')
    check(all(c.label.isprintable() and c.label.strip()==c.label for c in channels),'plain labels required')
    a,b=p.bounds(period)
    start,end=p.ticks(a),p.ticks(b)
    def read(db):
        budget=[500000]
        rows=[measure(db,c,start,end,a.tzinfo,budget) for c in channels]
        return dict(start=a.isoformat(),end_exclusive=b.isoformat(),period=period.model_dump(),channels=rows,
                    complete=all(x['complete'] for x in rows),duration_ms=(end-start)//MS,
                    scope='Binary signal time between usable adjacent samples. Counts include only observed edges in the period. Verify channel meaning separately.')
    result=p.archive_read(p.archive_file(key),read)
    check(result['archive_sha256']==digest,'archive changed')
    if __package__:from . import matrix
    else:import matrix
    result['report_id']=matrix.signature([p.store.VERSION,'duty',key,result])
    return result

class Split(p.Strict):
    rate_id:StrictInt=Field(gt=0,lt=2**63)
    state_id:StrictInt=Field(gt=0,lt=2**63)
    label:str=Field(min_length=1,max_length=40)
    unit:str=Field(min_length=1,max_length=12)
    active_high:StrictBool=True
    max_rate_gap_ms:StrictInt=Field(ge=1,le=86400000)
    max_state_gap_ms:StrictInt=Field(ge=1,le=86400000)
    method:Literal['step','linear']
    per:Literal['second','minute','hour']

def spans(rows,gaps,start,end,max_ticks):
    left=start
    previous=None
    idx=0
    for t,y in rows:
        if previous is not None:
            a,x=previous
            while idx<len(gaps) and gaps[idx][1]<a:idx+=1
            if (x is not None and y is not None and t-a<=max_ticks and t>start and a<end
                and (idx==len(gaps) or gaps[idx][0]>t)):
                lo=max(a,start)
                if lo>left:yield left,lo,None
                left=min(t,end)
                yield lo,left,(a,x,t,y)
        previous=(t,y)
    if left<end:yield left,end,None

def aggregate_group(streams,start,end,required,zone):
    # Each stream partitions the same period into known and unknown spans.
    current=[next(s) for s in streams]
    histogram=[0]*(len(streams)+1)
    left=start
    met=below=uncertain=longest=episodes=0
    since=None
    examples=[]
    while left<end:
        right=min(x[1] for x in current)
        check(left<right<=end,'invalid group boundary')
        count=sum(x[2] is not None and x[2][1] for x in current)
        missing=sum(x[2] is None for x in current)
        delta=right-left
        if not missing:histogram[count]+=delta
        deficient=count+missing<required
        if count>=required:met+=delta
        elif deficient:
            below+=delta
            if since is None:since=left
        else:uncertain+=delta
        if since is not None and (not deficient or right==end):
            stop=right if deficient else left
            episodes+=1
            longest=max(longest,stop-since)
            if len(examples)<10:
                examples.append(dict(start=p.stamp(since,zone),end_exclusive=p.stamp(stop,zone),duration_ms=(stop-since)/MS))
            since=None
        left=right
        if left<end:
            for i,x in enumerate(current):
                if x[1]==left:current[i]=next(streams[i])
    known=sum(histogram)
    check(met+below+uncertain==end-start and known<=met+below,'invalid group totals')
    return dict(by_active_count_ms=[v/MS for v in histogram],count_unknown_ms=(end-start-known)/MS,
                complete=known==end-start,required=required,met_ms=met/MS,below_ms=below/MS,
                uncertain_ms=uncertain/MS,below_segments=episodes,longest_below_ms=longest/MS if episodes else None,
                first_segments=examples)

def group_duty(key,digest,period,channels,required):
    check(2<=len(channels)<=16 and 1<=required<=len(channels),'select 2..16 channels and a valid minimum active count')
    check(len({x.archive_id for x in channels})==len({x.label.casefold() for x in channels})==len(channels),
          'expected unique channel IDs and labels')
    check(all(x.label.isprintable() and x.label.strip()==x.label and x.short_ms is None for x in channels),
          'plain labels required, omit short_ms for groups')
    a,b=p.bounds(period)
    start,end=p.ticks(a),p.ticks(b)
    def read(db):
        budget=[500000]
        inputs=[]
        streams=[]
        for ch in channels:
            meta,gaps,stats=metadata(db,ch,start,end)
            inputs.append(dict(**ch.model_dump(exclude_none=True),parameter=meta[0][0],context=stats))
            rows=samples(db,ch,start,end,budget,stats)
            streams.append(spans(rows,gaps,start,end,ch.max_gap_ms*MS))
        result=aggregate_group(streams,start,end,required,a.tzinfo)
        # Include trailing context in record limits and diagnostics.
        for stream in streams:
            for _ in stream:pass
        return dict(**result,start=a.isoformat(),end_exclusive=b.isoformat(),duration_ms=(end-start)//MS,
                    period=period.model_dump(),channels=inputs,
                    scope='Counts selected binary inputs, not physical devices. Only intervals bounded by usable samples. Unknowns may still allow a conclusive minimum count.')
    result=p.archive_read(p.archive_file(key),read)
    check(result['archive_sha256']==digest,'archive changed')
    if __package__:from . import matrix
    else:import matrix
    result['report_id']=matrix.signature([p.store.VERSION,'group_duty',key,result])
    return result

def group_pages(report,fmt):
    title='Работа группы за '+dict(shift='смену',day='сутки',month='месяц')[report['period']['kind']]
    threshold=report['required']
    def seconds(ms):return ms/1000 if ms is not None else None
    decisions=[('machine',[name,seconds(report[key]),100*report[key]/report['duration_ms']])
               for name,key in [('Минимум достигнут','met_ms'),('Ниже минимума','below_ms'),('Недостаточно данных','uncertain_ms')]]
    decisions.append(('total',['Период',seconds(report['duration_ms']),100]))
    counts=[('machine',[str(i),seconds(t),100*t/report['duration_ms']]) for i,t in enumerate(report['by_active_count_ms'])]
    unknown=report['count_unknown_ms']
    counts.append(('group',['Количество неизвестно',seconds(unknown),100*unknown/report['duration_ms']]))
    counts.append(('total',['Период',seconds(report['duration_ms']),100]))
    def local(s):return p.datetime.fromisoformat(s).strftime('%d.%m.%Y %H:%M:%S.%f')
    intervals=[('machine',[local(e['start']),local(e['end_exclusive']),seconds(e['duration_ms'])])
               for e in report['first_segments']]
    if not intervals:intervals=[('machine',['Нет наблюдаемых интервалов',None,None])]
    channels=[('machine',[c['label'],str(c['archive_id']),int(c['active_high']),c['max_gap_ms']]) for c in report['channels']]
    longest=seconds(report['longest_below_ms'])
    overview=f"Интервалов ниже минимума за период — {report['below_segments']}."
    if longest is not None:overview+=' Самый длинный длился '+format(longest,'.10g').replace('.',',')+' с.'
    sheets=[
        ('Итог',title+f" · минимум {threshold} из {len(channels)}",['Условие','Секунды','Доля периода, %'],decisions,
         [overview,'При неполных данных минимум проверяется по наименьшему и наибольшему возможному числу активных входов.']),
        ('Одновременность','Число активных входов',['Активных входов','Секунды','Доля периода, %'],counts,
         ['Для точного подсчёта нужны сведения обо всех входах. Неизвестное количество не означает отключение группы.']),
        ('Интервалы',f'Наблюдаемые интервалы ниже минимума {threshold}',['Начало','Конец без включения','Секунды'],intervals,
         [overview,'Показаны первые десять интервалов. Неопределённость прерывает наблюдаемый интервал.']),
        ('Входы','Сигналы группы',['Вход','ID ряда','Активный уровень','Макс. разрыв, мс'],channels,
         ['Учитываются только интервалы между пригодными записями. У каждого агрегата должен быть свой сигнал работы.'])]
    a,b=(p.datetime.fromisoformat(report[k]) for k in ('start','end_exclusive'))
    times=a.strftime('%d.%m.%Y %H:%M')+'  —  '+b.strftime('%d.%m.%Y %H:%M')+'   UTC'+report['start'][-6:]
    return dict(format=fmt,title=title,static_pages=sheets,flow=True,period=times+'   (конец исключён)',
                source='Архив SHA256  '+report['archive_sha256'][:16]+'     Расчёт  '+report['report_id'][:16],
                warning='Есть периоды без точного числа активных входов. См. лист «Одновременность».'
                        if unknown else 'Все входы покрыты в пределах заданных разрывов.')

def export_group(key,digest,period,channels,required,report_id,fmt):
    if __package__:from . import matrix_files
    else:import matrix_files
    with p.store.editor_lock():
        result=group_duty(key,digest,period,channels,required)
        check(result['report_id']==report_id,'group report changed')
        files=matrix_files.create(group_pages(result,fmt))
        return dict(report_id=report_id,archive_sha256=digest,complete=result['complete'],
                    files={k:p.write_artifact('proofs',k,data) for k,data in files.items()})

def integrate_pair(rates,states,start,end,method,per):
    from math import fsum
    scale=p.TICKS*{'second':1,'minute':60,'hour':3600}[per]
    amounts={k:[] for k in ['active','inactive','unknown']}
    duration={k:[0,0] for k in amounts}
    rate=next(rates)
    state=next(states)
    t=start
    while t<end:
        right=min(rate[1],state[1])
        check(rate[0]<=t<right<=end and state[0]<=t,'invalid interval partition')
        group='unknown' if state[2] is None else 'active' if state[2][1] else 'inactive'
        duration[group][int(rate[2] is not None)]+=right-t
        if rate[2] is not None:
            a,x,b,y=rate[2]
            mean=x if method=='step' else x+(y-x)*(((t-a)+(right-a))/(2*(b-a)))
            amounts[group].append(mean*(right-t))
        t=right
        if t<end:
            if rate[1]==t:rate=next(rates)
            if state[1]==t:state=next(states)
    by_state={k:dict(amount=fsum(amounts[k])/scale if good else None,rate_observed_ms=good/MS,rate_unknown_ms=bad/MS,
                     duration_ms=(good+bad)/MS) for k,(bad,good) in duration.items()}
    observed=sum(good for bad,good in duration.values())
    return dict(by_state=by_state,observed_amount=fsum(v for group in amounts.values() for v in group)/scale if observed else None,
                rate_unknown_ms=(end-start-observed)/MS,state_unknown_ms=sum(duration['unknown'])/MS,
                joint_ms=(observed-duration['unknown'][1])/MS,complete=observed==end-start and not sum(duration['unknown']))

def split_flows(key,digest,period,pairs):
    check(1<=len(pairs)<=8 and len({q.label.casefold() for q in pairs})==len(pairs),'select 1..8 distinct labels')
    check(all(q.rate_id!=q.state_id and all(s.isprintable() and s.strip()==s for s in (q.label,q.unit)) for q in pairs),
          'select different rate and state IDs and plain labels')
    a,b=p.bounds(period)
    start,end=p.ticks(a),p.ticks(b)
    def read(db):
        budget=[500000]
        result=[]
        for q in pairs:
            rate=Channel(archive_id=q.rate_id,label=q.label,max_gap_ms=q.max_rate_gap_ms)
            state=Channel(archive_id=q.state_id,label=q.label,max_gap_ms=q.max_state_gap_ms,active_high=q.active_high)
            _,rg,rs=metadata(db,rate,start,end)
            _,sg,ss=metadata(db,state,start,end)
            rs.pop('non_binary')
            rs['invalid_rate']=0
            left=spans(samples(db,rate,start,end,budget,rs,rate=True),rg,start,end,q.max_rate_gap_ms*MS)
            right=spans(samples(db,state,start,end,budget,ss),sg,start,end,q.max_state_gap_ms*MS)
            values=integrate_pair(left,right,start,end,q.method,q.per)
            # Exhaust context and enforce the shared sample limit even beyond the reporting boundary.
            for _ in left:pass
            for _ in right:pass
            result.append(dict(**q.model_dump(),**values,rate_context=rs,state_context=ss))
        from collections import Counter
        shared=sorted(k for k,n in Counter(q.rate_id for q in pairs).items() if n>1)
        return dict(start=a.isoformat(),end_exclusive=b.isoformat(),period=period.model_dump(),duration_ms=(end-start)//MS,
                    shared_rate_ids=shared,pairs=result,complete=all(x['complete'] for x in result),
                    scope='Signed rate integral. The left binary state applies until its confirmed next sample. Unknown intervals are separate. No extrapolation.')
    result=p.archive_read(p.archive_file(key),read)
    check(result['archive_sha256']==digest,'archive changed')
    if __package__:from . import matrix
    else:import matrix
    result['report_id']=matrix.signature([p.store.VERSION,'flow split',key,result])
    return result

def flow_pages(report,fmt):
    title='Расход за '+dict(shift='смену',day='сутки',month='месяц')[report['period']['kind']]
    summary=[]
    coverage=[]
    params=[]
    for r in report['pairs']:
        name=r['label']
        totals=[r['by_state'][k]['amount'] for k in ('active','inactive','unknown')]
        summary.append(('machine',[name,r['unit'],*totals,r['observed_amount']]))
        coverage.append(('machine',[name,r['joint_ms']/1000,r['rate_unknown_ms']/1000,r['state_unknown_ms']/1000,
                                    r['by_state']['unknown']['rate_observed_ms']/1000]))
        basis={'hour':'час','minute':'минута','second':'секунда'}[r['per']]
        method='Линейный' if r['method']=='linear' else 'Ступенчатый'
        params.append(('machine',[name,str(r['rate_id']),str(r['state_id']),int(r['active_high']),
                                  method,basis,r['max_rate_gap_ms'],r['max_state_gap_ms']]))
    sheets=[
        ('Расход',title,['Оборудование','Ед.','Активен','Неактивен','Неизвестно','Всего'],summary,
         ['Объёмы рассчитаны по показаниям расхода с учётом знака. В итог включены интервалы с неизвестным состоянием.',
          'Прочерк означает отсутствие пригодного интервала. Итоги по разным единицам не складываются.']),
        ('Покрытие','Полнота данных в секундах',
         ['Оборудование','Оба сигнала','Нет замера','Нет состояния','Только расход'],coverage,
         ['Пропуски двух сигналов могут пересекаться. Время с измеренным расходом равно сумме «Оба сигнала» и «Только расход».',
          'В столбце «Нет замера» показана длительность пропусков показаний, включая время без обоих сигналов.']),
        ('Параметры','Параметры расчёта',
         ['Оборудование','ID расхода','ID состояния','Активный уровень','Метод','Время','Макс. Q, мс','Макс. S, мс'],params,
         ['Идентификаторы относятся к архивным рядам. Метод применяется к расходу. Состояние удерживается до следующей пригодной точки.',
          'Q и S обозначают допустимый разрыв между точками расхода и состояния соответственно.'])]
    if report['shared_rate_ids']:
        sheets[0][-1].insert(0,'Один ряд расхода используется в нескольких строках. Сложение таких строк приведёт к двойному учёту.')
    a,b=(p.datetime.fromisoformat(report[k]) for k in ('start','end_exclusive'))
    period=a.strftime('%d.%m.%Y %H:%M')+'  —  '+b.strftime('%d.%m.%Y %H:%M')+'   UTC'+report['start'][-6:]
    n=sum(not r['complete'] for r in report['pairs'])
    return dict(format=fmt,title=title,static_pages=sheets,flow=True,period=period+'   (конец исключён)',
                source='Архив SHA256  '+report['archive_sha256'][:16]+'     Расчёт  '+report['report_id'][:16],
                warning=f'Неполное покрытие у {n} из {len(summary)} пар. Итоги относятся только к наблюдаемым интервалам.'
                        if n else 'Данные обоих сигналов покрывают весь период в пределах заданных разрывов.')

def pages(report,fmt):
    title='Состояния оборудования за '+dict(shift='смену',day='сутки',month='месяц')[report['period']['kind']]
    def seconds(ms):return ms/1000 if ms is not None else None
    def label(r):return f"{r['archive_id']}  {r['label']}"
    def local_time(iso):return p.datetime.fromisoformat(iso).strftime('%d.%m %H:%M:%S.%f')[:-3]
    summary=[]
    rules=[]
    examples=[]
    for r in report['channels']:
        summary.append(('machine',[label(r),seconds(r['active_ms']),seconds(r['inactive_ms']),seconds(r['unknown_ms']),
                                   r['starts'],r['stops'],r['completed'],r['short_cycles']]))
        rules.append(('machine',[label(r),int(r['active_high']),r['max_gap_ms'],r['short_ms'],
                                 seconds(r['shortest_ms']),seconds(r['longest_ms']),r['context']['inside']]))
        for event in r['short_examples']:
            examples.append(('machine',[label(r),local_time(event['start']),local_time(event['stop']),event['duration_ms']]))
    pages=[
        ('Состояния',title,['Ряд и сигнал','Активен, с','Неактивен, с','Нет данных, с','Вкл.','Выкл.','Циклов','Коротких'],summary,
         ['Включения и выключения считаются по переходам внутри периода. Цикл требует двух границ без разрыва.',
          'Прочерк означает, что расчёт недоступен или порог не задан. Длительности в сводке приведены в секундах.']),
        ('Условия','Условия расчёта и длительность циклов',
         ['Ряд и сигнал','Активное значение','Разрыв, мс','Порог, мс','Мин., с','Макс., с','Записей'],rules,
         ['Разрыв задаёт предельный интервал между пригодными точками. Короткий цикл длится строго меньше порога.',
          'Минимум и максимум учитывают завершённые циклы. Число записей включает все точки периода до проверки качества.'])]
    for i in range(0,len(examples),18):
        pages.append((f'Циклы {i//18+1}','Короткие включения',
                      ['Ряд и сигнал','Начало','Конец','Длительность, мс'],examples[i:i+18],
                      ['Показаны первые восемь коротких циклов каждого сигнала. Время отображается до миллисекунд.',
                       'Длительности рассчитаны до округления отметок. Полное количество указано в сводке.']))
    a,b=(p.datetime.fromisoformat(report[k]) for k in ('start','end_exclusive'))
    period=a.strftime('%d.%m.%Y %H:%M')+'  —  '+b.strftime('%d.%m.%Y %H:%M')+'   UTC'+report['start'][-6:]
    count=sum(not r['complete'] for r in report['channels'])
    return dict(format=fmt,title=title,static_pages=pages,period=period+'   (конец исключён)',
                source='Архив SHA256  '+report['archive_sha256'][:16]+'     Расчёт  '+report['report_id'][:16],
                warning=f'Неполное покрытие у {count} из {len(summary)} сигналов. Пропуски исключены из длительностей состояний.'
                        if count else 'Все интервалы покрыты в пределах заданных разрывов.')

def export(key,digest,period,channels,report_id,fmt,*,flow=False):
    if __package__:from . import matrix_files
    else:import matrix_files
    with p.store.editor_lock():
        result=(split_flows if flow else review)(key,digest,period,channels)
        check(result['report_id']==report_id,'flow report changed' if flow else 'duty report changed')
        files=matrix_files.create((flow_pages if flow else pages)(result,fmt))
        return dict(report_id=report_id,archive_sha256=digest,complete=result['complete'],
                    files={k:p.write_artifact('proofs',k,data) for k,data in files.items()})
