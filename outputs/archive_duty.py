"""Duty totals from a pinned, closed schema 6 archive. No extrapolation."""
from itertools import groupby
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

def samples(db,ch,start,end,budget,stats):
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
        elif type(value) not in (int,float) or value not in (0,1):stats['non_binary']+=1
        else:state=bool(value)==ch.active_high
        yield t,state

def measure(db,ch,start,end,zone,budget):
    key=ch.archive_id
    meta=db.execute('select itemid from items where id=? limit 2',(key,)).fetchall()
    check(len(meta)==1 and type(meta[0][0]) is int,'unknown or ambiguous archive ID')
    gaps=db.execute("""select t_start,t_end from skipped_data_regions where layer=0 and archive_itemid=?
                       and t_start<=? and t_end>=? order by t_start limit 1001""",
                    (key,end+ch.max_gap_ms*MS,start-ch.max_gap_ms*MS)).fetchall()
    check(len(gaps)<=1000 and all(type(a) is type(b) is int and a<=b for a,b in gaps),'invalid skipped regions')
    stats=dict(read=0,inside=0,duplicate_records=0,shutdowns=0,bad_quality=0,non_binary=0,skipped_regions=len(gaps))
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

def export(key,digest,period,channels,report_id,fmt):
    if __package__:from . import matrix_files
    else:import matrix_files
    with p.store.editor_lock():
        result=review(key,digest,period,channels)
        check(result['report_id']==report_id,'duty report changed')
        files=matrix_files.create(pages(result,fmt))
        return dict(report_id=report_id,archive_sha256=digest,complete=result['complete'],
                    files={k:p.write_artifact('proofs',k,data) for k,data in files.items()})
