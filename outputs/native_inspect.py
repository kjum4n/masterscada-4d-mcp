"""Bounded read-only inventory of trusted native project copies. No user SQL."""
from collections import Counter,deque
from typing import Literal
from pydantic import Field,StrictInt,StrictBool
import re,json
from io import BytesIO
if __package__:from . import native_workspace as w
else:import native_workspace as w
n,store,p,er,m,check=w.n,w.store,w.p,w.er,w.m,w.check
KINDS={'object':'Object','attribute':'Attribute','field':'Struct.Field','tag':'Tag','screen':'View.Screen',
       'report':'Report','report_column':'Report.ArchiveSourceColumn','archive':'ArchiveTemplate','limit_alarm':'LimitAlarm',
       'rate_alarm':'RateOfChangeAlarm','st':'Program.ProgramST','lad':'Program.ProgramLD','fbd':'Program.ProgramFBD'}
Kind=Literal['object','attribute','field','tag','screen','report','report_column','archive','limit_alarm','rate_alarm','st','lad','fbd']
class Survey(p.Strict):
    kinds:list[Kind]=Field(default_factory=list,max_length=13,description='Search these categories. Empty for counts and optional trace only.')
    text:str=Field(default='',max_length=80,description='Literal substring of stored display or reference name.')
    offset:StrictInt=Field(default=0,ge=0,le=250000)
    limit:StrictInt=Field(default=40,ge=1,le=200)
    seeds:list[w.Id]=Field(default_factory=list,max_length=12,description='Trace these item IDs, including fields or report columns.')
    direction:Literal['consumers','providers','both']='both'
    depth:StrictInt=Field(default=2,ge=1,le=6)
    max_nodes:StrictInt=Field(default=60,ge=2,le=200)
    paths:StrictBool=True

def graph(seeds,neighbours,direction,depth,cap):
    nodes={s:0 for s in seeds}
    queue=deque(seeds)
    links=set()
    limited=False
    while queue:
        src=queue.popleft()
        if nodes[src]>=depth:continue
        for provider,consumer in neighbours(src,direction,cap+1):
            if (provider,consumer) in links:continue
            dest=provider if consumer==src else consumer
            if len(links)>=512 or (dest not in nodes and len(nodes)>=cap):
                limited=True
                continue
            links.add((provider,consumer))
            if dest not in nodes:
                nodes[dest]=nodes[src]+1
                queue.append(dest)
    return dict(nodes=[dict(id=i,depth=level) for i,level in nodes.items()],
                edges=[dict(provider=a,consumer=b) for a,b in sorted(links)],limited=limited)

def inspect(q,query):
    types=dict(q('select name,typeid from types'))
    lookup={k:types.get('MasterSCADA.'+v) for k,v in KINDS.items()}
    totals={k:q('select count(*) from items where typeid=?',t)[0][0] if t is not None else 0 for k,t in lookup.items()}
    targets=[lookup[k] for k in query.kinds if lookup[k] is not None]
    found=[]
    if targets:
        args=[query.limit+1,query.offset,types['DisplayName'],types['RefName'],*targets]
        sql="""select first ? skip ? i.itemid,i.typeid,substring(d."VALUE" from 1 for 180),substring(r."VALUE" from 1 for 180)
            from items i left join propsstr d on d.itemid=i.itemid and d.typeid=?
            left join propsstr r on r.itemid=i.itemid and r.typeid=?
            where i.typeid in ("""+','.join('?' for _ in targets)+')'
        if query.text:
            sql+=' and (d."VALUE" containing ? or r."VALUE" containing ?)'
            args.extend([query.text,query.text])
        labels={v:k for k,v in lookup.items()}
        found=[dict(id=i,kind=labels[t],name=a,reference=b) for i,t,a,b in q(sql+' order by i.itemid',*args)]
    def links(i,d,limit):
        # In the store ReadValue points from consumer to provider.
        if d!='providers':
            yield from q('select first ? targetid,sourceid from links where typeid=? and targetid=? order by sourceid',limit,types['MasterSCADA.ReadValue'],i)
        if d!='consumers':
            yield from q('select first ? targetid,sourceid from links where typeid=? and sourceid=? order by targetid',limit,types['MasterSCADA.ReadValue'],i)
    trace=graph(query.seeds,links,query.direction,query.depth,query.max_nodes)
    cache={}
    def get(i):
        if i not in cache:
            check(len(cache)<4096,'ownership traversal limit, reduce page size')
            result=q("""select first 1 t.name,substring(d."VALUE" from 1 for 160),
                substring(r."VALUE" from 1 for 160),l.sourceid from items i
                join types t on t.typeid=i.typeid
                left join propsstr d on d.itemid=i.itemid and d.typeid=?
                left join propsstr r on r.itemid=i.itemid and r.typeid=?
                left join links l on l.targetid=i.itemid and l.typeid=?
                where i.itemid=? order by l.sourceid""",types['DisplayName'],types['RefName'],types['Own'],i)
            check(result,'unknown item '+str(i))
            t,label,ref,parent=result[0]
            cache[i]=dict(id=i,type=t,label=label or ref or '',parent=parent)
        return cache[i]
    for item in trace['nodes']+found[:query.limit]:
        node=get(item['id'])
        item.update(node)
        if not query.paths:continue
        chain=[];seen=set()
        while node and node['id'] not in seen and len(chain)<40:
            seen.add(node['id']);chain.append(node)
            node=get(node['parent']) if node['parent'] else None
        item['path']=' / '.join(x['label'] for x in reversed(chain) if x['label'])
        item['path_incomplete']=node is not None
        item['owner']=next((x['id'] for x in chain[1:] if x['type'] in ('MasterSCADA.Object','MasterSCADA.Report','MasterSCADA.View.Screen',
            'MasterSCADA.Program.ProgramLD','MasterSCADA.Program.ProgramFBD','MasterSCADA.Program.ProgramST')),None)
    return dict(counts=totals,items=found[:query.limit],more=len(found)>query.limit,trace=trace,
                scope='Stored types, not runtime equipment counts. Only direct ReadValue edges followed up to requested depth. Paths omit unnamed nodes.')

def audit(rows,signal=None,text=''):
    groups={};data=[];problems=Counter();references=Counter()
    for item in rows:
        s=item.get('data')
        if s is None:
            problems['unavailable']+=1
            data.append(dict(report=item['id'],name='',issues=['unavailable'],error=item['unavailable']))
            continue
        issues=[];links=[];unbound=[];refs=[];used=[]
        if not s['sources'] and not any(x['kind']!='StiPage' for x in s['components']):issues.append('empty_page')
        if s['pages']!=1:issues.append('multiple_pages')
        fields=[s['name']]
        for d in s['sources']:
            fields.append(d['name'])
            for c in d['columns']:
                fields.append(c['name'])
                if c['kind'] not in ('MsArchiveBindedColumn','MsVariableColumn'):continue
                key=d['name']+'.'+c['name']
                if not c['link']:unbound.append(key)
                else:
                    links.append(c['link'])
                    if signal and c['link']==signal:refs.append(key)
        if unbound:issues.append('missing_binding')
        if len(set(links))<len(links):issues.append('reused_signal')
        for b in s['bands']:
            if b['source'] and b['source'] not in {d['name'] for d in s['sources']}:issues.append('unknown_source')
            if b['filters']:
                try:er.conditions(s,b['name'])
                except (p.ToolError,ValueError,TypeError,KeyError):issues.append('custom_filter')
        for c in s['components']:
            fields.extend([c['name'],c['text'] or ''])
            if refs and any(k in (c['text'] or '') for k in refs):used.append(c['name'])
        if signal and not refs:continue
        if text and not any(text.casefold() in (v or '').casefold() for v in fields):continue
        digest=er.schema(s)
        if 'empty_page' not in issues:groups.setdefault(digest,[]).append(s['report'])
        issues=sorted(set(issues))
        problems.update(issues);references.update(set(links))
        data.append(dict(report=s['report'],name=s['name'],issues=issues,schema_id=digest,pages=s['pages'],
            sources=len(s['sources']),bindings=len(links),distinct_signals=len(set(links)),unbound=unbound[:30],
            components=len(s['components']),filters=sum(len(b['filters']) for b in s['bands']),parameters=len(s['variables']),
            matched_columns=refs,referencing_cells=used[:60]))
    return dict(scanned=len(rows),reports=data,issues=dict(problems),signals=len(references),
                shared_signals=[dict(signal=k,reports=v) for k,v in references.most_common(30) if v>1],
                compatible=[dict(schema_id=k,reports=v) for k,v in groups.items() if len(v)>1],
                scope='Stored report entries. Empty pages may be inherited placeholders. Flags are review hints. Cell references use literal name matching.')

def scan(revision,query,read_db):
    check(len(query.kinds)==len(set(query.kinds)) and (not query.text or query.kinds),'choose distinct categories for search')
    check(query.text==query.text.strip() and all(c.isprintable() for c in query.text),'plain substring required')
    if query.seeds:w.unique(query.seeds,min(12,query.max_nodes))
    with store.editor_lock():
        h=w.active(revision)
        with n.scratch(n.directory(revision),h['files']) as job:
            with read_db(next(n.directory(job).glob('*.fdb'))) as q:
                return dict(revision=revision,**inspect(q,query))

def review(revision,ids,signal,text,offset,read_db):
    check(0<=offset<=250000 and not (ids is not None and offset),'report offset')
    check(len(text)<=120,'text length')
    if ids is not None:w.unique(ids)
    if signal is not None:w.unique([signal])
    more=False
    with store.editor_lock():
        h=w.active(revision)
        with n.scratch(n.directory(revision),h['files']) as job:
            if ids is None:
                with read_db(next(n.directory(job).glob('*.fdb'))) as q:
                    rows=q("select first 65 skip ? i.itemid from items i join types t on i.typeid=t.typeid where t.name='MasterSCADA.Report' order by 1",offset)
                    ids=[i for i, in rows[:64]]
                    more=len(rows)>64
            reports=w.bundle(job,ids,tolerate=True) if ids else []
            return dict(revision=revision,more=more,**audit(reports,signal,text))

def impact(revision,signal,depth,read_db):
    w.unique([signal])
    query=Survey(seeds=[signal],direction='consumers',depth=depth,max_nodes=150)
    with store.editor_lock():
        h=w.active(revision)
        with n.scratch(n.directory(revision),h['files']) as job:
            with read_db(next(n.directory(job).glob('*.fdb'))) as q:
                data=inspect(q,query)
                ids=[i for i, in q("select first 65 i.itemid from items i join types t on i.typeid=t.typeid where t.name='MasterSCADA.Report' order by 1")]
            selected=w.bundle(job,ids[:64],tolerate=True) if ids else []
            return dict(revision=revision,signal=signal,**data,review=dict(more=len(ids)>64,**audit(selected,signal)))

# Bounded same-session receipts avoid reopening a large native DB solely for export.
from collections import OrderedDict
from threading import Lock
cache=OrderedDict()
guard=Lock()
def remember(data):
    raw=json.dumps(data,ensure_ascii=False,allow_nan=False,indent=1).encode()
    check(len(raw)<=6*1024**2,'result too large, reduce page size')
    key=m.signature([store.VERSION,data])
    with guard:
        cache[key]=raw
        cache.move_to_end(key)
        while len(cache)>6:cache.popitem(last=False)
    return dict(data,snapshot_id=key)

def workbook(data):
    from openpyxl import Workbook
    from openpyxl.styles import Font,PatternFill,Alignment
    from openpyxl.utils import get_column_letter
    from math import ceil
    categories=dict(zip(KINDS,['Объекты','Атрибуты','Поля структур','Теги','Мнемосхемы','Отчёты','Архивные колонки',
        'Шаблоны архива','Предельные аварии','Аварии по скорости изменения','Программы ST','Программы LAD','Программы FBD']))
    alerts=dict(missing_binding='Нет привязки',reused_signal='Повторное использование сигнала',
        empty_page='Пустая страница',multiple_pages='Несколько страниц',unavailable='Не удалось прочитать',
        custom_filter='Особый фильтр',unknown_source='Источник не найден')
    book=Workbook()
    book.remove(book.active)
    def sheet(name,headers,widths,rows):
        ws=book.create_sheet(name)
        ws.sheet_view.showGridLines=False
        ws.freeze_panes='B2'
        ws.sheet_properties.pageSetUpPr.fitToPage=True
        ws.page_setup.orientation='landscape'
        ws.page_setup.fitToWidth=1
        ws.page_setup.fitToHeight=0
        ws.print_title_rows='1:1'
        for i,width in enumerate(widths,1):ws.column_dimensions[get_column_letter(i)].width=width
        for i,row in enumerate([headers,*rows],1):
            nlines=max(ceil(len(str(x))/max(6,width*.77)) for x,width in zip(row,widths))
            ws.row_dimensions[i].height=32 if i==1 else min(390,max(27,nlines*16+8))
            for j,value in enumerate(row,1):
                if isinstance(value,str):value=''.join(c if c.isprintable() else ' ' for c in value)[:32767]
                if isinstance(value,int) and abs(value)>999999999999999:value=str(value)
                cell=ws.cell(i,j,value)
                if isinstance(value,str):cell.data_type='s'
                cell.fill=PatternFill('solid',fgColor='174967' if i==1 else ('EDF6F6' if i%2==0 else 'FFFFFF'))
                cell.font=Font(name='Calibri',size=11,bold=i==1,color='FFFFFF' if i==1 else '193D50')
                cell.alignment=Alignment(vertical='center',horizontal='left',wrap_text=True,indent=1)
        ws.auto_filter.ref=ws.dimensions
    review=data.get('review',data)
    summary=[['Ревизия',data['revision']],['Страница неполная','Да' if data.get('more') or review.get('more') else 'Нет']]
    if 'trace' in data:
        summary.extend([['Узлы в трассировке',len(data['trace']['nodes'])],['Связи ReadValue',len(data['trace']['edges'])],
            ['Ограничение размера графа достигнуто','Да' if data['trace']['limited'] else 'Нет']])
    if 'reports' in review:
        summary.extend([['Проверено отчётов',review['scanned']],['В выборке',len(review['reports'])],['Уникальные сигналы',review['signals']]])
    if 'signal' in data:summary.append(['Проверяемый сигнал',data['signal']])
    if 'counts' in data:
        summary.append(['Состав проекта','Число записей в базе, включая шаблоны и вложенные элементы'])
        summary.extend([[categories.get(k,k),v] for k,v in data['counts'].items()])
    if 'reports' in review:
        for k,v in review['issues'].items():summary.append([alerts.get(k,k),v])
        summary.append(['Как читать замечания','Пустая страница может наследовать макет. Повторная привязка может быть намеренной.'])
    sheet('Обзор',['Показатель','Результат'],[44,55],summary)
    if 'trace' in data:
        for name,items in [('Поиск',data['items']),('Узлы',data['trace']['nodes'])]:
            if items:sheet(name,['ID','Имя','Тип','Владелец','Путь','Глубина'],[16,37,39,16,86,14],
                [[i['id'],i['label'],i['type'],i.get('owner'),i.get('path'),i.get('depth')] for i in items])
        nodes={i['id']:i['label'] for i in data['trace']['nodes']}
        if nodes:sheet('Связи',['Источник ID','Источник','Потребитель ID','Потребитель'],[20,44,20,44],
            [[e['provider'],nodes[e['provider']],e['consumer'],nodes[e['consumer']]] for e in data['trace']['edges']])
    if 'reports' in review:
        sheet('Отчёты',['ID','Наименование','Источники','Связи','Фильтры','Параметры','Замечания','Колонки сигнала','Ячейки'],[15,42,16,15,15,16,34,45,42],
            [[r['report'],r['name'],r.get('sources'),r.get('bindings'),r.get('filters'),r.get('parameters'),
              ', '.join(alerts.get(k,k) for k in r['issues']),', '.join(r.get('matched_columns',[])),', '.join(r.get('referencing_cells',[]))] for r in review['reports']])
        if review['compatible']:
            sheet('Совместимость',['Схема','ID совместимых отчётов'],[78,64],
                  [[g['schema_id'],', '.join(map(str,g['reports']))] for g in review['compatible']])
        if review.get('shared_signals'):
            sheet('Общие сигналы',['ID сигнала','Используется в отчётах'],[28,35],
                  [[g['signal'],g['reports']] for g in review['shared_signals']])
    out=BytesIO()
    book.save(out)
    return out.getvalue()

def export(revision,snapshot_id,format):
    with guard:raw=cache.get(snapshot_id)
    check(raw,'run the query again in this session')
    data=json.loads(raw)
    check(data['revision']==revision,'snapshot revision mismatch')
    with store.editor_lock():
        w.active(revision)
        docs={}
        if format in ('xlsx','both'):docs['xlsx']=workbook(data)
        if format in ('json','both'):docs['json']=raw
        return dict(revision=revision,snapshot_id=snapshot_id,files={k:p.write_artifact('proofs',k,b) for k,b in docs.items()})
