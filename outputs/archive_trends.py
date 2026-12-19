"""Aligned trends from closed layer-0 archives, with no interpolation or carry-forward."""
from itertools import groupby
from math import isfinite
from html import escape
from pydantic import Field,StrictInt
if __package__:from . import periods as p
else:import periods as p
check=p.check

class Pen(p.Strict):
    archive_id:StrictInt=Field(gt=0,lt=2**63)
    label:str=Field(min_length=1,max_length=36)
    unit:str=Field(default='',max_length=12)

def series(db,pen,edges,budget,zone):
    key=pen.archive_id
    meta=db.execute('select itemid from items where id=? limit 2',(key,)).fetchall()
    check(len(meta)==1 and type(meta[0][0]) is int,'unknown or ambiguous archive ID')
    bins=[dict(records=0,good=0,minimum=None,maximum=None,last=None,skipped=False) for _ in edges[1:]]
    raw=db.execute("""select source_time,value,status_code from data_raw where layer=0 and archive_itemid=?
                   and source_time>=? and source_time<? order by source_time limit ?""",
                   (key,edges[0],edges[-1],budget[0]+1))
    slot=duplicates=shutdowns=invalid=0
    minimum=maximum=None
    for t,group in groupby(raw,key=lambda x:x[0]):
        check(type(t) is int and edges[0]<=t<edges[-1],'invalid timestamp')
        while t>=edges[slot+1]:slot+=1
        bucket=bins[slot]
        n=0
        for _,v,code in group:
            budget[0]-=1
            check(budget[0]>=0,'maximum 500000 records per preview')
            bucket['records']+=1
            n+=1
        if n>1:
            duplicates+=n
            continue
        if type(code) is int and code==0x00A80000:
            shutdowns+=1
            continue
        if type(code) is not int or code!=0 or type(v) not in (float,int) or not isfinite(v) or abs(v)>1e15:
            invalid+=1
            continue
        if minimum is None or minimum[0]>v:minimum=(v,t)
        if maximum is None or maximum[0]<v:maximum=(v,t)
        bucket.update(minimum=v if not bucket['good'] else min(bucket['minimum'],v),
                      maximum=v if not bucket['good'] else max(bucket['maximum'],v),
                      last=v,good=bucket['good']+1)
    gaps=db.execute("""select t_start,t_end from skipped_data_regions where archive_itemid=? and layer=0
                     and t_start<? and t_end>=? limit 1001""",(key,edges[-1],edges[0])).fetchall()
    check(len(gaps)<=1000 and all(type(a) is type(b) is int and a<=b for a,b in gaps),'invalid skipped regions')
    for i,bucket in enumerate(bins):
        bucket['skipped']=any(a<edges[i+1] and b>=edges[i] for a,b in gaps)
    def extreme(x):return dict(value=x[0],time=p.stamp(x[1],zone)) if x else None
    return dict(**pen.model_dump(),parameter=meta[0][0],records=sum(b['records'] for b in bins),
                good=sum(b['good'] for b in bins),minimum=extreme(minimum),maximum=extreme(maximum),
                invalid=invalid,duplicate_records=duplicates,shutdowns=shutdowns,skipped_regions=len(gaps),
                empty_bins=sum(not b['good'] for b in bins),buckets=bins)

def preview(key,digest,pens,period,bins):
    check(1<=len(pens)<=6 and 2<=bins<=96 and bins*len(pens)<=288,'select 1..6 pens, 2..96 bins, at most 288 cells')
    check(len({pen.archive_id for pen in pens})==len(pens) and
          len({pen.label.casefold() for pen in pens})==len(pens),'unique archive IDs and pen labels required')
    check(all(s.isprintable() and s.strip()==s for pen in pens for s in (pen.label,pen.unit)),'plain labels and units required')
    a,b=p.bounds(period)
    start,stop=p.ticks(a),p.ticks(b)
    # Use microsecond boundaries so the returned ISO axis is exact.
    edges=[start+((stop-start)*i//(bins*10))*10 for i in range(bins+1)]
    def read(db):
        budget=[500000]
        return dict(edges=[p.stamp(t,a.tzinfo) for t in edges],
                    pens=[series(db,pen,edges,budget,a.tzinfo) for pen in pens])
    result=p.archive_read(p.archive_file(key),read)
    check(result['archive_sha256']==digest,'archive changed')
    return result

def draw(data):
    colors=['#00766B','#2859AA','#9342A4','#BC510E','#286874','#8B3E59']
    height=158+len(data['pens'])*192
    out=[f'<svg xmlns="http://www.w3.org/2000/svg" width="1100" height="{height}" viewBox="0 0 1100 {height}" font-family="Segoe UI,Arial,sans-serif">',
         '<title>Архивные тренды</title>','<rect width="100%" height="100%" fill="#F3F6FA"/>']
    def text(x,y,value,size=13,color='#364E65',weight=400,align='start'):
        out.append(f'<text x="{x}" y="{y}" text-anchor="{align}" font-size="{size}" font-weight="{weight}" fill="{color}">{escape(str(value))}</text>')
    def line(x,y,x2,y2,c='#D9E1E9',width=1):
        out.append(f'<path d="M{x:.2f} {y:.2f}L{x2:.2f} {y2:.2f}" stroke="{c}" stroke-width="{width}"/>')
    times=[p.datetime.fromisoformat(t) for t in data['edges']]
    text(30,38,'Архивные тренды',25,'#142D46',650)
    text(1070,36,times[0].strftime('%d.%m.%Y %H:%M')+' – '+times[-1].strftime('%d.%m.%Y %H:%M')+'    UTC'+data['edges'][0][-6:],15,align='end')
    text(30,66,'Диапазон значений за интервал и последняя точка. Отдельный масштаб для каждого ряда.',15)
    text(30,90,'Розовый фон — пропуск архива или исключённые записи. Серый — нет отсчётов.',14)
    for index,pen in enumerate(data['pens']):
        top=108+index*192
        color=colors[index]
        bins=pen['buckets']
        w=900/len(bins)
        out.append(f'<rect x="20" y="{top}" width="1060" height="180" rx="8" fill="white"/>')
        title=pen['label']+(' · '+pen['unit'] if pen['unit'] else '')
        text(42,top+26,title,16,color,650)
        text(1050,top+26,f'ID {pen["archive_id"]}    Пригодно {pen["good"]} из {pen["records"]}',14,align='end')
        base=top+141
        for i,b in enumerate(bins):
            flag=b['skipped'] or b['records']!=b['good']
            if flag or not b['good']:
                fill='#FEE6E5' if flag else '#EFF2F6'
                out.append(f'<rect x="{150+i*w:.2f}" y="{base-98}" width="{w:.2f}" height="98" fill="{fill}"/>')
        for k in sorted({0,len(bins)//4,len(bins)//2,3*len(bins)//4,len(bins)}):
            x=150+k*w
            line(x,base-98,x,base)
            text(round(x),base+23,times[k].strftime('%d.%m %H:%M'),12,align='end' if k==len(bins) else 'middle')
        if not pen['good']:
            text(600,base-41,'Нет пригодных данных',16,align='middle')
            continue
        lo,hi=pen['minimum']['value'],pen['maximum']['value']
        def y(v):return base-49 if hi==lo else base-(v-lo)/(hi-lo)*98
        for v in ([lo,hi] if lo!=hi else [lo]):
            line(150,y(v),1050,y(v))
            text(134,round(y(v))+4,format(v,'.6g'),12,align='end')
        for i,b in enumerate(bins):
            if not b['good']:continue
            x=150+(i+.5)*w
            line(x,y(b['minimum']),x,y(b['maximum']),color,3)
            out.append(f'<circle cx="{x:.2f}" cy="{y(b["last"]):.2f}" r="3.4" fill="{color}"/>')
    text(30,height-19,'SHA256  '+data['archive_sha256'][:16],12)
    text(1070,height-19,'Правая граница исключена',12,align='end')
    return ''.join(out)+'</svg>'
