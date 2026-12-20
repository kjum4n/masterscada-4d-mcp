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
    bins=[dict(records=0,good=0,minimum=None,maximum=None,last=None,skipped=False,shutdowns=0,invalid=0,duplicates=0) for _ in edges[1:]]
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
            bucket['duplicates']+=n
            duplicates+=n
            continue
        if type(code) is int and code==0x00A80000:
            bucket['shutdowns']+=1
            shutdowns+=1
            continue
        if type(code) is not int or code!=0 or type(v) not in (float,int) or not isfinite(v) or abs(v)>1e15:
            bucket['invalid']+=1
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

def preview(key,digest,pens,period,bins,*,grid=False):
    if grid:
        check(1<=len(pens)<=16 and 2<=bins<=96 and bins*len(pens)<=768,'select 1..16 pens, 2..96 bins, at most 768 cells')
    else:check(1<=len(pens)<=6 and 2<=bins<=96 and bins*len(pens)<=288,'select 1..6 pens, 2..96 bins, at most 288 cells')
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

def coverage(data,minimum):
    from collections import Counter
    pens=data['pens']
    edges=data['edges']
    def state(b):
        if b['skipped']:return 'skipped'
        if b['shutdowns']:return 'shutdown'
        if b['duplicates'] or b['invalid']:return 'mixed' if b['good'] else 'rejected'
        if not b['good']:return 'empty'
        return 'ok' if b['good']>=minimum else 'sparse'
    for pen in pens:
        cells=pen.pop('buckets')
        pen['states']=[state(b) for b in cells]
        pen['counts']=dict(Counter(pen['states']))
        pen['samples']=[b['good'] for b in cells]
    runs=[]
    common=peak=0
    for i in range(len(edges)-1):
        missing=[x['archive_id'] for x in pens if not x['samples'][i]]
        peak=max(peak,len(missing))
        if not missing:continue
        common+=int(len(missing)==len(pens))
        if runs and runs[-1]['ids']==missing and runs[-1]['stop_exclusive']==edges[i]:
            runs[-1].update(stop_exclusive=edges[i+1],bins=runs[-1]['bins']+1)
        else:runs.append(dict(start=edges[i],stop_exclusive=edges[i+1],ids=missing,bins=1))
    data.update(minimum=minimum,zero_good_runs=runs,all_zero_bins=common,peak_zero_channels=peak,
                scope='Record density per bin only. Empty bins may reflect change-only logging. Counts include good points even in marked regions. No inference about equipment downtime.')
    data['svg']=draw_coverage(data)
    return data

def draw_coverage(data):
    pens=data['pens']
    times=[p.datetime.fromisoformat(t) for t in data['edges']]
    n=len(times)-1
    height=232+42*len(pens)
    body=[]
    def label(x,y,t,size=14,colour='#25435B',bold=False,align='start'):
        body.append(f'<text x="{x}" y="{y}" fill="{colour}" text-anchor="{align}" font-weight="{700 if bold else 400}" font-size="{size}">{escape(str(t))}</text>')
    def box(x,y,w,h,colour,title=''):
        tip='<title>'+escape(title)+'</title>' if title else ''
        body.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="3" fill="{colour}">{tip}</rect>')
    colors={'ok':('#007765','Норма'),'sparse':('#F6C667','Мало точек'),'mixed':('#D68626','Часть исключена'),
            'rejected':('#AB3244','Все исключены'),'empty':('#DAE3E9','Нет записей'),
            'skipped':('#7A52A0','Пропуск архива'),'shutdown':('#385676','Останов')}
    box(0,0,1240,height,'#F5F8FB')
    label(24,35,'Покрытие архива',24,bold=True)
    span=times[0].strftime('%d.%m.%Y %H:%M')+' — '+times[-1].strftime('%d.%m.%Y %H:%M')+'   UTC'+data['edges'][0][-6:]
    label(1210,33,span,16,align='end')
    for i,(color,title) in enumerate(colors.values()):
        box(25+i*171,57,17,17,color)
        label(49+i*171,71,title)
    label(25,109,'Сигнал',14,bold=True)
    label(1215,109,'Норма',14,bold=True,align='end')
    step=878/n
    for i in sorted({0,n//4,n//2,3*n//4,n}):
        fmt='%d.%m %H:%M' if (times[-1]-times[0]).days else '%H:%M:%S'
        label(252+i*step,109,times[i].strftime(fmt),13,align='end' if i==n else 'middle' if i else 'start')
    for j,pen in enumerate(pens):
        y=122+j*42
        name=pen['label']
        label(25,y+21,name if len(name)<=21 else name[:20]+'…',14,bold=True)
        label(1215,y+21,str(pen['counts'].get('ok',0))+' / '+str(n),14,align='end')
        for i,(state,count) in enumerate(zip(pen['states'],pen['samples'])):
            color,title=colors[state]
            tip=f"{name} · ID {pen['archive_id']} · {times[i].isoformat()} · {title} · {count}"
            box(252+i*step,y,step-2,31,color,tip)
            if step>len(str(count))*9+12:
                label(251+(i+.5)*step,y+21,count,14,'#143448' if state in ('empty','sparse','mixed') else 'white',True,'middle')
    y=height-76
    label(25,y,f"В ячейках указано число пригодных точек. Порог для нормы — {data['minimum']}. Интервалы с пропусками или исключёнными записями отмечены отдельно.")
    label(25,y+25,f"Интервалов без пригодных записей сразу по всем сигналам — {data['all_zero_bins']} из {n}",15,bold=True)
    label(25,y+52,'При записи по изменению пустой интервал возможен и при исправной связи.',14)
    label(1215,y+52,'SHA256  '+data['archive_sha256'][:16],13,align='end')
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1240 {height}" font-family="Arial, sans-serif" role="img"><title>Покрытие архива</title>'+''.join(body)+'</svg>'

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
