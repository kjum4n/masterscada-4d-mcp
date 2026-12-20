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

class ExpectedWire(p.Strict):
    widget:w.Id
    direction:Literal['display','command']
    signal:w.Id
    property:str=Field(min_length=1,max_length=160)
    terminal:w.Id|None=None

def check_wires(rows,expected):
    findings=[]
    providers={}
    for x in rows:
        if x['direction'] in ('broken','ambiguous'):
            findings.append(dict(code=x['direction'],connection=x['id']))
        if x['direction']=='display':
            providers.setdefault(x['terminal'],set()).add(x['signal'])
    for pin,signals in providers.items():
        if len(signals)>1:findings.append(dict(code='multiple_providers',terminal=pin,signals=sorted(signals)))
    checked=[]
    for rule in expected:
        matched=[x for x in rows if x['direction']==rule.direction and x['widget']==rule.widget and
                 x['property']==rule.property and (rule.terminal is None or rule.terminal==x['terminal'])]
        state=('missing' if not matched else 'ambiguous' if len(matched)!=1 else
               'match' if rule.signal==matched[0]['signal'] else 'wrong_signal')
        report=dict(expected=rule.model_dump(),state=state,connections=[x['id'] for x in matched],
                    actual=sorted({x['signal'] for x in matched}))
        checked.append(report)
        if state!='match':findings.append(dict(code=state,expectation=len(checked)-1))
    return dict(checked=checked,issues=findings,passed=not findings and bool(expected))

def screen_data(q,screen):
    types=dict(q('select name,typeid from types'))
    exists=q('select typeid from items where itemid=?',screen)
    check(exists and exists[0][0]==types.get('MasterSCADA.View.ViewDeclarationInObject'),'expected native screen')
    own=types['Own']
    links=q("""select first 513 edge.itemid,a.sourceid,b.targetid
        from links base join items box on box.itemid=base.targetid and box.typeid=?
        join links part on part.sourceid=box.itemid and part.typeid=?
        join items edge on edge.itemid=part.targetid and edge.typeid=?
        left join links a on a.targetid=edge.itemid and a.typeid=?
        left join links b on b.sourceid=edge.itemid and b.typeid=?
        where base.sourceid=? and base.typeid=? order by edge.itemid""",
        types['MasterSCADA.View.Connections'],own,types['MasterSCADA.View.Connection'],
        types['Scheme.InLink'],types['Scheme.OutLink'],screen,own)
    check(len(links)<=512,'screen connection limit exceeded')
    cache={}
    def node(i):
        if i not in cache:
            check(len(cache)<4096,'screen traversal limit')
            labels=q("""select first 2 t.name,substring(d."VALUE" from 1 for 160),
                substring(r."VALUE" from 1 for 160),l.sourceid from items n join types t on t.typeid=n.typeid
                left join propsstr d on d.itemid=n.itemid and d.typeid=?
                left join propsstr r on r.itemid=n.itemid and r.typeid=?
                left join links l on l.targetid=n.itemid and l.typeid=? where n.itemid=?""",
                types['DisplayName'],types['RefName'],own,i)
            cache[i]=labels[0] if len(labels)==1 else None
        return cache[i]
    def endpoint(i):
        path=set()
        widget=label=prop=None
        j=i
        while j and j!=screen:
            if j in path or len(path)>=48:return None
            path.add(j)
            rec=node(j)
            if not rec:return None
            kind,name,ref,parent=rec
            if i==j:prop=ref or name
            if not widget and kind in ('MasterSCADA.View.ViewUsage','MasterSCADA.View.JournalUsage'):
                widget=j
                label=name or ref
            if kind=='MasterSCADA.View.ViewDeclarationInObject':return None
            if not widget and kind in ('MasterSCADA.Object','MasterSCADA.Program.ProgramST','MasterSCADA.Program.ProgramFBD','MasterSCADA.Program.ProgramLD'):break
            j=parent
        if not i:return None
        return dict(id=i,widget=widget if j==screen else None,name=label,property=prop)
    def origin(i):
        route=[]
        visited=set()
        while i and i not in visited and len(visited)<32:
            visited.add(i)
            item=node(i)
            if not item:break
            kind,name,ref,parent=item
            if kind in ('MasterSCADA.ObjectInstance','MasterSCADA.Object'):
                return dict(owner=i,owner_name=name or ref,signal_path=route[::-1])
            if not (name or ref) or max(len(name or ''),len(ref or ''))>=160:break
            route.append(dict(type=kind,name=name or ref))
            i=parent
        return dict(owner=None,owner_name=None,signal_path=[])
    result=[]
    counts=Counter(i for i,a,b in links)
    for cid,src,dst in links:
        a,b=endpoint(src),endpoint(dst)
        row=dict(id=cid,source=src,target=dst,direction='broken')
        if counts[cid]>1:row['direction']='ambiguous'
        elif a and b:
            if bool(a['widget'])!=bool(b['widget']):
                pin,signal,direction=(a,b,'command') if a['widget'] else (b,a,'display')
                row.update(widget=pin['widget'],name=pin['name'],property=pin['property'],terminal=pin['id'],
                           signal=signal['id'],signal_name=signal['property'],direction=direction,**origin(signal['id']))
            else:row['direction']='internal' if a['widget'] else 'other'
        result.append(row)
    return result

def screen_wires(rev,screen,expected,offset,limit,read_db):
    w.unique([screen])
    check(0<=offset<=512 and 1<=limit<=100 and len(expected)<=64,'invalid screen bounds')
    with store.editor_lock():
        h=w.active(rev)
        with n.scratch(n.directory(rev),h['files']) as job:
            with read_db(next(n.directory(job).glob('*.fdb'))) as q:
                rows=screen_data(q,screen)
    return dict(revision=rev,screen=screen,total=len(rows),offset=offset,items=rows[offset:offset+limit],
                more=offset+limit<len(rows),counts=dict(Counter(x['direction'] for x in rows)),
                scope='Direct stored View.Connection edges only. Direction does not establish program behavior.',
                **check_wires(rows,expected))

def archive_uses(wires,reports):
    # Current-value report variables and command buttons do not imply archive consumers.
    uses=[]
    for screen,rows in wires:
        for row in rows:
            if row['direction']=='display' and row.get('property')=='ReferenceParameter':
                uses.append(dict(kind='reference_pin',screen=screen,widget=row['widget'],
                                 terminal=row['terminal'],signal=row['signal']))
    for report in reports:
        for src in report['sources']:
            for col in src['columns']:
                if col['kind']=='MsArchiveBindedColumn':
                    uses.append(dict(kind='report_archive',report=report['report'],source=src['name'],
                                     column=col['name'],signal=col.get('link')))
    check(len(uses)<=512,'too many consumers, reduce selection')
    return uses

def archive_coverage_rows(uses,settings):
    counts=Counter()
    missing=[]
    for item in uses:
        i=item['signal']
        meta=settings.get(i)
        if not i:status='unbound'
        elif not meta:status='unsupported'
        elif type(meta.get('enabled')) is not bool:status='unknown'
        elif not meta['enabled']:
            status='disabled'
            if i not in missing:missing.append(i)
        elif not meta['template']:status='enabled_without_template'
        else:status='configured'
        item['status']=status
        counts[status]+=1
    defaults=sorted({u['signal'] for u in uses if u['status']=='enabled_without_template'})
    configured=sorted({item['signal'] for item in uses if item['status']=='configured'} | set(defaults))
    wanted=[dict(id=i,type=settings[i]['type']) for i in configured
            if settings[i].get('type') in ('BOOL','INT','DINT','REAL','LREAL')]
    batches=[dict(expected=wanted[i:i+6]) for i in range(0,len(wanted),6)]
    return dict(consumers=uses,counts=dict(counts),signals=list(settings.values()),disabled_ids=missing,
                runtime_batches=batches,unsupported_runtime_ids=sorted(set(configured)-{x['id'] for x in wanted}),
                node_default_ids=defaults,
                all_inputs_planned=bool(uses) and counts['configured']+counts['enabled_without_template']==len(uses) and len(wanted)==len(configured),
                scope='Stored reference pins and archive columns only. Some displays need current data only. Verify samples in Runtime.')

class DisplayColumn(w.ColumnBinding):
    widget:w.Id
    terminal:w.Id

def compare_display_columns(wires,doc,expected):
    check(len(expected)<=64 and len({(x.source,x.column,x.widget,x.terminal) for x in expected})==len(expected),
          'select up to 64 distinct display and column pairs')
    columns=archive_uses([], [doc])
    names=Counter((r['source'],r['column']) for r in columns)
    displays=[r for r in wires if r['direction']=='display']
    terminal_count=Counter(r['terminal'] for r in displays)
    inventory=[]
    for item in columns:
        matches=[row for row in displays if item['signal'] and row['signal']==item['signal']]
        state=('ambiguous' if names[(item['source'],item['column'])]!=1 else
               'unbound' if not item['signal'] else 'not_displayed' if not matches else
               'ambiguous' if any(terminal_count[r['terminal']]!=1 for r in matches) else 'displayed')
        inventory.append(dict(item,state=state,connections=[r['id'] for r in matches[:16]],
                              total_connections=len(matches),more=len(matches)>16))
    checked=[]
    for rule in expected:
        hits=[r for r in columns if (r['source'],r['column'])==(rule.source,rule.column)]
        pins=[r for r in displays if (r['widget'],r['terminal'])==(rule.widget,rule.terminal)]
        report_id=hits[0]['signal'] if len(hits)==1 else None
        screen_id=pins[0]['signal'] if len(pins)==1 else None
        problems=[]
        if not hits:problems.append('missing_column')
        elif len(hits)!=1:problems.append('ambiguous_column')
        elif not report_id:problems.append('unbound_column')
        elif report_id!=rule.signal:problems.append('wrong_column_signal')
        if not pins:problems.append('missing_display')
        elif len(pins)!=1 or terminal_count[rule.terminal]!=1:problems.append('ambiguous_display')
        elif screen_id!=rule.signal:problems.append('wrong_display_signal')
        checked.append(dict(expected=rule.model_dump(),column_signal=report_id,display_signal=screen_id,
                            issues=problems,passed=not problems))
    issues=check_wires(wires,[])['issues']
    return dict(report=doc['report'],columns=inventory,display_count=len(displays),
                counts=dict(Counter(x['state'] for x in inventory)),checked=checked,screen_issues=issues,
                passed=all(r['passed'] for r in checked) and not issues if checked else None,
                scope='Exact stored display and archive-column signal IDs. Commands excluded. Unlisted columns are inventory only. No check of units or actual samples.')

def screen_report(rev,screen,report,expected,read_db):
    w.unique([screen,report])
    check(len(expected)<=64,'select up to 64 pairs')
    with store.editor_lock():
        h=w.active(rev)
        with n.scratch(n.directory(rev),h['files']) as job:
            doc=w.bundle(job,[report])[0]['data']
            with read_db(next(n.directory(job).glob('*.fdb'))) as q:
                wires=screen_data(q,screen)
            return dict(revision=rev,screen=screen,**compare_display_columns(wires,doc,expected))

def archive_paths(uses,settings,sources):
    paths=[]
    valid=[]
    for i in sorted({u['signal'] for u in uses if u['signal']}):
        dest=settings.get(i)
        choices=sources.get(i,[])
        provider=choices[0] if len(choices)==1 else None
        source=settings.get(provider)
        if not dest:reason='unsupported_input'
        elif not choices:reason='no_direct_provider'
        elif len(choices)>1:reason='multiple_providers'
        elif not source:reason='unsupported_provider'
        elif provider==i:reason='self_link'
        elif source['type']!=dest['type']:reason='type_mismatch'
        elif dest['type'] not in ('REAL','LREAL','INT','DINT','BOOL'):reason='unsupported_type'
        else:reason=None
        entry=dict(signal=i,provider=provider,reason=reason)
        if not reason:
            entry.update(batch_index=len(valid)//3,path_index=len(valid)%3)
            valid.append(dict(signal=i,provider=provider,type=dest['type']))
        paths.append(entry)
    provider_ids=sorted({x['provider'] for x in valid})
    return dict(paths=paths,providers=[settings[i] for i in provider_ids],
                path_batches=[dict(paths=valid[i:i+3]) for i in range(0,len(valid),3)],
                scope='One direct ReadValue hop per input. Linked signals can have different quality, scale and history. Never substitute automatically.')

def archive_coverage(rev,screens,reports,read_db,trace_sources=False,snapshot=None):
    check(screens or reports,'select screens or reports')
    if screens:w.unique(screens,8)
    if reports:w.unique(reports,8)
    with store.editor_lock():
        h=w.active(rev)
        with n.scratch(n.directory(rev),h['files']) as job:
            report_data=[x['data'] for x in w.bundle(job,reports)] if reports else []
            with read_db(next(n.directory(job).glob('*.fdb'))) as q:
                uses=archive_uses([(i,screen_data(q,i)) for i in screens],report_data)
                ids=sorted({u['signal'] for u in uses if u.get('signal')})
                check(len(ids)<=48,'choose up to 48 distinct inputs')
                sources={}
                if trace_sources:
                    for i in ids:
                        sources[i]=[row[0] for row in q("""select first 2 l.targetid from links l
                            join types t on t.typeid=l.typeid where l.sourceid=? and t.name='MasterSCADA.ReadValue'
                            order by l.targetid""",i)]
                inputs=sorted(set(ids)|{v[0] for v in sources.values() if len(v)==1})
                inspectable=[]
                owners={}
                for i in inputs:
                    match=q("""select first 2 o.name,obj.itemid from items i join types t on t.typeid=i.typeid
                        join links ownlink on ownlink.targetid=i.itemid join types linkkind on linkkind.typeid=ownlink.typeid
                        join items obj on obj.itemid=ownlink.sourceid join types o on o.typeid=obj.typeid
                        where i.itemid=? and t.name='MasterSCADA.Attribute' and linkkind.name='Own' and o.name in ('MasterSCADA.Object','MasterSCADA.ObjectInstance')""",i)
                    if match:
                        inspectable.append(i)
                        if len(match)==1:owners[i]=match[0]
            settings={}
            for pos in range(0,len(inspectable),48):
                selection=inspectable[pos:pos+48]
                result=store.invoke(job,'native',dict(job=job,signal_archives=[dict(id=i) for i in selection]))
                check(not result['changed'] and result['before']==result['after'] and
                      selection==[x['id'] for x in result['after']],'unexpected archive selection')
                settings.update({x['id']:{k:v for k,v in x.items() if k!='links'} for x in result['after']})
            result=dict(revision=rev,**archive_coverage_rows(uses,{i:settings[i] for i in ids if i in settings}))
            if trace_sources:result['origins']=archive_paths(uses,settings,sources)
            if snapshot is not None:
                if __package__:from . import native_design as design
                else:import native_design as design
                return design.check_snapshot(result,owners,w.info(h)['project_guid'],snapshot)
            return result

def route_difference(old,new,revision,baseline,screen,offset,limit):
    from collections import defaultdict
    def index(rows):
        result=defaultdict(list)
        for row in rows:
            if row['direction'] in ('display','command'):
                result[row['terminal']].append({k:row.get(k) for k in (
                    'widget','name','direction','property','signal','owner','owner_name','signal_path')})
        return result
    source,target=index(old),index(new)
    changes=[]
    patches=[]
    commands_changed=0
    ambiguous=0
    unaffected=0
    broken=[sum(x['direction'] in ('broken','ambiguous') for x in rows) for rows in (old,new)]
    for pin in sorted(set(source)|set(target)):
        a,b=source[pin],target[pin]
        if max(len(a),len(b))>1:
            reason='ambiguous_terminal'
            ambiguous+=1
        elif not a:reason='added'
        elif not b:reason='removed'
        elif a==b:
            unaffected+=1
            continue
        elif a[0]['direction']!=b[0]['direction']:reason='direction_changed'
        elif a[0]['widget']!=b[0]['widget'] or a[0]['property']!=b[0]['property']:reason='endpoint_changed'
        elif a[0]['signal']!=b[0]['signal']:
            reason='signal_changed'
            if b[0]['direction']=='display' and b[0]['property'] in ('Designer.Font.Text','Designer.Layer.IsVisible'):
                patches.append(dict(terminal=pin,current_signal=b[0]['signal'],signal=a[0]['signal']))
        else:reason='metadata_changed'
        command=any(x['direction']=='command' for x in a+b)
        commands_changed+=int(command)
        changes.append(dict(terminal=pin,reason=reason,command=command,before=a[:2],after=b[:2],counts=[len(a),len(b)]))
    complete=not ambiguous and not any(broken)
    proposal=None
    if complete and 2<=len(patches)<=24 and len(patches)==len(changes):
        if __package__:from . import native_design as design
        else:import native_design as design
        try:design.display_plan(new,[design.DisplayPatch(**x) for x in patches])
        except p.ToolError:pass
        else:proposal=dict(expected_revision=revision,screen=screen,patches=patches)
    return dict(revision=revision,baseline=baseline,screen=screen,complete=complete,
                unchanged=unaffected,changed=len(changes),counts=dict(Counter(c['reason'] for c in changes)),
                command_changes=commands_changed,commands_unchanged=not commands_changed if complete else None,
                unresolved_before=broken[0],unresolved_after=broken[1],display_restore_preview=proposal,
                changes=changes[offset:offset+limit],offset=offset,more=offset+limit<len(changes),
                scope='Direct display and command routes by terminal, ignoring edge IDs. Missing or repeated terminals are not paired by name. Display proposal requires a separate offline plan.')

def ancestor(rev,depth):
    check(1<=depth<=16,'select 1..16 revisions')
    active=w.active(rev)
    base=active
    meta=w.info(active)
    seen={rev}
    for _ in range(depth):
        parent=base['parent']
        check(parent and parent not in seen,'missing or cyclic revision history')
        seen.add(parent)
        base=w.receipt(parent)[0]
        prior=w.info(base)
        check(prior['project_guid']==meta['project_guid'] and prior['name']==meta['name'],'different project')
    return active,base

def diagram_items(graph):
    items={}
    def add(kind,key,data):
        check((kind,key) not in items,'duplicate diagram identifier')
        items[kind,key]=data
    add('program',graph['id'],dict(name=graph.get('name'),language=graph['language'],editable=graph.get('editable')))
    for pin in graph['pins']:add('interface',pin['id'],pin)
    def walk(nodes,parent):
        for pos,node in enumerate(nodes):
            key=node['id']
            values={k:node.get(k) for k in ('kind','name','type','reference','template','field','value')}
            add('element',key,dict(values,parent=parent,order=pos))
            add('position',key,dict(x=node.get('x'),y=node.get('y')))
            for p in node.get('ports') or ():
                port=p['port']
                add('block_pin',port['id'],dict(port,parent=key,free=p.get('free'),field=p.get('field'),value=p.get('value')))
            walk(node.get('children') or (),key)
    walk(graph['nodes'],None)
    wires=Counter()
    broken=0
    for edge in graph['edges']:
        if not edge['source'] or not edge['target']:
            broken+=1
            continue
        wires[edge['source']['id'],edge['target']['id'],edge.get('modifier')]+=1
    return items,wires,broken

def diagram_delta(before,after):
    check(before['id']==after['id'] and before['language']==after['language'] in ('LAD','FBD'),'different program')
    a,wa,ba=diagram_items(before)
    b,wb,bb=diagram_items(after)
    changes=[]
    for kind,key in sorted(a.keys()|b.keys()):
        x,y=a.get((kind,key)),b.get((kind,key))
        if x==y:continue
        if kind=='position' and (x is None or y is None):continue
        fields=sorted(k for k in x.keys()|y.keys() if x.get(k)!=y.get(k)) if x and y else []
        changes.append(dict(kind=kind,id=key,action='added' if x is None else 'removed' if y is None else 'changed',
                            fields=fields,before=x,after=y))
    for wire in sorted(wa.keys()|wb.keys(),key=str):
        if wa[wire]!=wb[wire]:
            changes.append(dict(kind='wire',source=wire[0],target=wire[1],modifier=wire[2],before=wa[wire],after=wb[wire]))
    return dict(program_id=before['id'],language=before['language'],changes=changes,
                changed=len(changes),counts=dict(Counter(c['kind'] for c in changes)),broken_before=ba,broken_after=bb,
                layout_only=bool(changes and not ba and not bb and all(c['kind']=='position' for c in changes)))

class VectorPair(p.Strict):
    left:w.Id
    right:w.Id

def logic_compare(rev,left,right,depth,bindings):
    if __package__:from . import native_vectors as vectors
    else:import native_vectors as vectors
    w.unique([left])
    w.unique([right])
    check(0<=depth<=16 and (depth or left!=right),'select two programs or an ancestor up to depth 16')
    with store.editor_lock():
        if depth:current,base=ancestor(rev,depth)
        else:current=base=w.active(rev)
        def load(head,program):
            check(any(x['id']==program and x.get('language') in ('LAD','FBD') for x in head['rows']),'unknown diagram')
            with n.scratch(n.directory(head['revision']),head['files']) as job:
                graph=store.invoke(job,'native',dict(job=job,id=program))
                check(graph['id']==program,'diagram selection mismatch')
                return vectors.vectors(graph)[0]
        a=load(base,left)
        b=load(current,right)
    return dict(left_revision=base['revision'],right_revision=rev,left_program=left,right_program=right,
                left_language=a['language'],right_language=b['language'],**vectors.compare(a,b,bindings))

def diagram_compare(rev,programs,depth,offset,limit):
    w.unique(programs,8)
    check(0<=offset<=1000000 and 1<=limit<=50,'invalid diagram page')
    with store.editor_lock():
        current,base=ancestor(rev,depth)
        def read(h):
            check(set(programs)<={x['id'] for x in h['rows'] if x.get('language') in ('FBD','LAD')},
                  'select diagrams present in both revisions')
            with n.scratch(n.directory(h['revision']),h['files']) as job:
                rows=store.invoke(job,'native',dict(job=job,programs=programs))
                check([r['id'] for r in rows]==programs,'diagram selection mismatch')
                return rows
        old,new=read(base),read(current)
    summaries=[]
    changes=[]
    for x,y in zip(old,new,strict=True):
        out=diagram_delta(x,y)
        changes.extend(dict(c,program_id=x['id']) for c in out.pop('changes'))
        summaries.append(out)
    return dict(revision=rev,baseline=base['revision'],programs=summaries,total=len(changes),offset=offset,
                changes=changes[offset:offset+limit],more=offset+limit<len(changes),
                scope='Fields exposed by native_read, recursive node order, positions and directed wire multiplicity. No inference of behavior or compilation. Unsupported literals may be hidden.')

def screen_diff(rev,screen,depth,offset,limit,read_db):
    w.unique([screen])
    check(1<=depth<=16 and 0<=offset<=1024 and 1<=limit<=32,'invalid screen diff range')
    with store.editor_lock():
        active,base=ancestor(rev,depth)
        def read(receipt):
            with n.scratch(n.directory(receipt['revision']),receipt['files']) as job:
                with read_db(next(n.directory(job).glob('*.fdb'))) as q:return screen_data(q,screen)
        return route_difference(read(base),read(active),rev,base['revision'],screen,offset,limit)

class ScreenOwner(p.Strict):
    owner:w.Id
    widgets:list[w.Id]=Field(min_length=1,max_length=64)

def owner_index(groups):
    check(1<=len(groups)<=16 and len(set(g.owner for g in groups))==len(groups),'select 1..16 distinct equipment owners')
    index={widget:g.owner for g in groups for widget in g.widgets}
    check(len(index)==sum(len(g.widgets) for g in groups) and len(index)<=128,'select up to 128 distinct widgets')
    return index

def owner_review(rows,index,rev,screen):
    issues=[]
    checked=0
    expected=[]
    candidates={}
    broken=sum(r['direction'] in ('broken','ambiguous') for r in rows)
    selected={}
    for r in rows:
        if r['direction'] not in ('display','command') or r['widget'] not in index:continue
        selected.setdefault(r['widget'],[]).append(r)
        path=tuple((x['type'],x['name']) for x in r['signal_path'])
        if r['direction']=='display' and path:
            candidates.setdefault((r['owner'],r['property'],path),[]).append(r['signal'])
    for widget,owner in index.items():
        pins=selected.get(widget,[])
        if not pins:issues.append(dict(widget=widget,expected_owner=owner,reason='no_direct_route'))
        for r in pins:
            if not r['owner'] or not r['signal_path']:reason='unknown_owner_or_path'
            elif owner!=r['owner']:reason='wrong_owner'
            else:
                checked+=1
                continue
            issues.append(dict(widget=widget,expected_owner=owner,actual_owner=r['owner'],direction=r['direction'],
                               terminal=r['terminal'],signal=r['signal'],reason=reason))
            if (reason=='wrong_owner' and len(pins)==1 and r['direction']=='display' and
                r['property'] in ('Designer.Font.Text','Designer.Layer.IsVisible')):
                path=tuple((x['type'],x['name']) for x in r['signal_path'])
                match=candidates.get((owner,r['property'],path),[])
                if len(match)==1 and match[0]!=r['signal']:
                    expected.append(dict(terminal=r['terminal'],current_signal=r['signal'],signal=match[0]))
    proposal=None
    if not broken and len(expected)==len(issues) and 2<=len(expected)<=24:
        if __package__:from . import native_design as design
        else:import native_design as design
        try:design.display_plan(rows,[design.DisplayPatch(**x) for x in expected])
        except p.ToolError:pass
        else:proposal=dict(expected_revision=rev,screen=screen,patches=expected)
    return dict(revision=rev,screen=screen,checked_widgets=len(index),matched_routes=checked,
                passed=not issues and not broken,unresolved_screen_connections=broken,
                issues=issues[:64],issue_count=len(issues),truncated=len(issues)>64,display_swap_preview=proposal,
                scope='Explicit owner expectations only. Check field roles separately. A proposed display permutation requires native_display_swap_plan and independent review. Never proposes command changes.')

def screen_owners(rev,screen,groups,read_db):
    w.unique([screen])
    index=owner_index(groups)
    with store.editor_lock():
        h=w.active(rev)
        with n.scratch(n.directory(rev),h['files']) as job:
            with read_db(next(n.directory(job).glob('*.fdb'))) as q:
                return owner_review(screen_data(q,screen),index,rev,screen)

class WidgetPair(p.Strict):
    template:w.Id
    candidate:w.Id

def compare_routes(source,target,template_owner,candidate_owner,pairs):
    check(1<=len(pairs)<=32 and len({x.template for x in pairs})==len(pairs)==len({x.candidate for x in pairs}),
          'select distinct widget pairs')
    check(template_owner!=candidate_owner,'select different equipment owners')
    issues=[]
    checked=0
    def group(rows,widget):
        result={}
        for row in rows:
            if row.get('widget')==widget and row['direction'] in ('command','display'):
                result.setdefault((row['direction'],row.get('property') or ''),[]).append(row)
        return result
    for n,pair in enumerate(pairs):
        left=group(source,pair.template)
        right=group(target,pair.candidate)
        if not left and not right:issues.append(dict(pair=n,code='no_routes'))
        for key in sorted(left.keys()|right.keys()):
            a,b=left.get(key,[]),right.get(key,[])
            issue=dict(pair=n,direction=key[0],property=key[1])
            if not a:reason='extra_route'
            elif not b:reason='missing_route'
            elif len(a)!=1 or len(b)!=1 or not key[1]:reason='ambiguous'
            else:
                x,y=a[0],b[0]
                issue.update(template_signal=x['signal'],candidate_signal=y['signal'],
                             template_owner=x['owner'],candidate_owner=y['owner'],
                             template_path=x['signal_path'],candidate_path=y['signal_path'])
                if not x['signal_path'] or not y['signal_path']:reason='unknown_path'
                elif x['owner']!=template_owner:reason='wrong_template_owner'
                elif y['owner']!=candidate_owner:reason='wrong_candidate_owner'
                elif x['signal_path']!=y['signal_path']:reason='wrong_path'
                else:
                    checked+=1
                    continue
            issues.append(dict(issue,code=reason))
    return dict(pairs=len(pairs),matched=checked,passed=bool(checked and not issues),issues=issues[:48],
                issue_count=len(issues),truncated=len(issues)>48,
                scope='Direct paired command/display routes only. Compares nearest equipment owner and relative typed names.')

def screen_template(rev,screen,template_owner,candidate_owner,pairs,target_screen,read_db):
    w.unique([template_owner,candidate_owner])
    w.unique([screen])
    if target_screen is not None:w.unique([target_screen])
    check(1<=len(pairs)<=32,'select 1..32 widget pairs')
    with store.editor_lock():
        h=w.active(rev)
        with n.scratch(n.directory(rev),h['files']) as job:
            with read_db(next(n.directory(job).glob('*.fdb'))) as q:
                source=screen_data(q,screen)
                target=source if target_screen in (None,screen) else screen_data(q,target_screen)
    return dict(revision=rev,screen=screen,target_screen=target_screen or screen,
                **compare_routes(source,target,template_owner,candidate_owner,pairs))

def suggest_pairs(source,target,template_owner,candidate_owner):
    from collections import defaultdict
    check(template_owner!=candidate_owner,'select different equipment owners')
    problems=[]
    def group(rows,owner,side):
        widgets=defaultdict(list)
        signatures=defaultdict(list)
        for row in rows:
            if row['direction'] in ('command','display'):widgets[row['widget']].append(row)
        for key,items in sorted(widgets.items()):
            if not any(r.get('owner')==owner for r in items):continue
            pins=set()
            descriptor=[]
            for item in items:
                pin=item['direction'],item.get('property')
                if item.get('owner')!=owner:reason='mixed_ownership'
                elif not pin[1] or not item.get('signal_path'):reason='incomplete_path'
                elif pin in pins:reason='repeated_pin'
                else:
                    descriptor.append((*pin,tuple((p['type'],p['name']) for p in item['signal_path'])))
                    pins.add(pin)
                    continue
                problems.append(dict(code=reason,side=side,widget=key))
                break
            else:signatures[tuple(sorted(descriptor))].append(key)
        return signatures
    left=group(source,template_owner,'template')
    right=group(target,candidate_owner,'candidate')
    pairs=[]
    for key in sorted(set(left)|set(right)):
        a,b=left.get(key,[]),right.get(key,[])
        if len(a)==len(b)==1:
            pairs.append(dict(template=a[0],candidate=b[0]))
        else:
            reason='duplicate_signature' if max(len(a),len(b))>1 else 'unmatched'
            problems.append(dict(code=reason,template=a[:32],candidate=b[:32],counts=[len(a),len(b)]))
    invalid=sum(x['direction'] in ('broken','ambiguous') for x in source)
    if source is not target:invalid+=sum(x['direction'] in ('broken','ambiguous') for x in target)
    if invalid:problems.append(dict(code='unresolved_screen_connections',count=invalid))
    if not pairs:problems.append(dict(code='no_pairs'))
    if len(pairs)>32:problems.append(dict(code='selection_too_large'))
    return dict(pairs=pairs[:32],matched=len(pairs),complete=not problems,
                issues=problems[:48],issue_count=len(problems),truncated=len(problems)>48 or len(pairs)>32,
                scope='Suggestions by current direct routes. Independently check widget roles. Crossed wiring can also produce a unique match.')

def screen_suggest(rev,screen,template_owner,candidate_owner,target_screen,read_db):
    w.unique([template_owner,candidate_owner])
    w.unique([screen])
    if target_screen is not None:w.unique([target_screen])
    with store.editor_lock():
        h=w.active(rev)
        with n.scratch(n.directory(rev),h['files']) as job:
            with read_db(next(n.directory(job).glob('*.fdb'))) as q:
                source=screen_data(q,screen)
                target=source if target_screen in (None,screen) else screen_data(q,target_screen)
    return dict(revision=rev,screen=screen,target_screen=target_screen or screen,
                **suggest_pairs(source,target,template_owner,candidate_owner))

class PopupExpected(p.Strict):
    action:w.Id
    source:w.Id
    target:w.Id

def popup_scope(i,parents):
    seen=set()
    previous=None
    for _ in range(64):
        if not i or i in seen:break
        seen.add(i)
        options=parents(i)
        if len(options)!=1:break
        kind,i=options[0]
        if kind in ('MasterSCADA.HMI.ExternalLibrary','MasterSCADA.ExternalLibrary','MasterSCADA.ExternalLibrary.Main'):
            return 'external_library'
        if kind=='MasterSCADA.ProjectLibrary':return 'project_library'
        if kind=='MasterSCADA.HMI.RootItem':
            return 'project' if previous=='MasterSCADA.Objects' and not i else 'unknown'
        previous=kind
    return 'unknown'

def popup_summary(rows,expected,source,target,offset,limit,source_scope='all'):
    groups={}
    for row in rows:groups.setdefault(row['action'],[]).append(row)
    output=[]
    scopes=Counter()
    by_id={}
    for i,items in groups.items():
        item=dict(items[0])
        if len(items)!=1:
            item=dict(action=i,alternatives=len(items))
            status='ambiguous'
        elif not item['source'] or not item['event']:status='missing_owner'
        elif item['event_type']!='MasterSCADA.View.MouseEvent':status='unsupported_event'
        elif item['source_type'] not in ('MasterSCADA.View.ViewDeclarationUsage','MasterSCADA.View.ViewUsage'):
            status='unsupported_source'
        elif not item['parameter']:status='missing_window_parameter'
        elif not item['connection'] or not item['target']:status='unresolved_target'
        elif item['target_type'] not in ('MasterSCADA.View.ViewDeclarationUsage','MasterSCADA.View.ViewDeclarationInObject'):
            status='unsupported_target'
        elif item['source']==item['target']:status='self_reference'
        else:status='linked'
        item['status']=status
        by_id[i]=item
        scope_set={x['source_scope'] for x in items}
        scopes[next(iter(scope_set)) if len(scope_set)==1 else 'mixed']+=1
        if any((source_scope=='all' or x['source_scope']==source_scope) and
               (source is None or x['source']==source) and (target is None or x['target']==target) for x in items):
            output.append(item)
    checks=[]
    for rule in expected:
        row=by_id.get(rule.action)
        if not row:result='missing_action'
        elif row['status']!='linked':result=row['status']
        elif row['source']!=rule.source:result='wrong_source'
        elif row['target']!=rule.target:result='wrong_target'
        else:result='match'
        checks.append(dict(action=rule.action,result=result))
    return dict(total=len(groups),scope_counts=dict(scopes),source_scope=source_scope,selected=len(output),items=output[offset:offset+limit],more=offset+limit<len(output),
                counts=dict(Counter(x['status'] for x in output)),checks=checks,
                expectations_met=all(r['result']=='match' for r in checks) if checks else None,
                scope='Stored OpenDialog actions including library declarations. Expected IDs checked across all rows. No runtime click, inheritance resolution or execution.')

def popup_inventory(q):
    types=dict(q("select name,typeid from types"))
    if 'MasterSCADA.View.Action.OpenDialog' not in types:return []
    own=types['Own']
    rows=q("""select first 1025 a.itemid,e.itemid,et.name,src.itemid,st.name,p.itemid,c.itemid,target.itemid,tt.name
from items a
left join links ev on ev.targetid=a.itemid and ev.typeid=?
left join items e on e.itemid=ev.sourceid left join types et on et.typeid=e.typeid
left join links events on events.targetid=e.itemid and events.typeid=?
left join links holder on holder.targetid=events.sourceid and holder.typeid=?
left join items src on src.itemid=holder.sourceid left join types st on st.typeid=src.typeid
left join links paramlink on paramlink.sourceid=a.itemid and paramlink.typeid=? and exists
(select 1 from propsnum def where def.itemid=paramlink.targetid and def.typeid=? and def."VALUE"=1)
left join items p on p.itemid=paramlink.targetid and p.typeid=?
left join links sink on sink.targetid=p.itemid and sink.typeid=?
left join items c on c.itemid=sink.sourceid and c.typeid=?
left join links pin on pin.targetid=c.itemid and pin.typeid=?
left join items target on target.itemid=pin.sourceid left join types tt on tt.typeid=target.typeid
where a.typeid=? order by a.itemid""",own,own,own,own,types['DefId'],types['MasterSCADA.View.Param'],
        types['Scheme.OutLink'],types['MasterSCADA.View.Connection'],types['Scheme.InLink'],types['MasterSCADA.View.Action.OpenDialog'])
    check(len(rows)<=1024,'too many popup actions')
    names={}
    def text(i,kind):
        if not i or kind not in types:return None
        key=i,kind
        if key not in names:
            props=q('select first 2 substring("VALUE" from 1 for 120) from propsstr where itemid=? and typeid=?',i,types[kind])
            names[key]=props[0][0] if len(props)==1 else None
        return names[key]
    parent_cache={}
    def parents(i):
        if i not in parent_cache:
            check(len(parent_cache)<8192,'too many popup owners')
            parent_cache[i]=q("""select first 2 t.name,l.sourceid from items i join types t on t.typeid=i.typeid
left join links l on l.targetid=i.itemid and l.typeid=? where i.itemid=?""",own,i)
        return parent_cache[i]
    return [dict(source_scope=popup_scope(src,parents),target_scope=popup_scope(dst,parents),action=a,event=e,event_type=et,source=src,source_type=st,parameter=param,
        connection=conn,target=dst,target_type=dt,source_label=text(src,'DisplayName'),
        target_label=text(dst,'DisplayName'),event_subtype=text(e,'SubTypeName')) for a,e,et,src,st,param,conn,dst,dt in rows]

def popup_routes(rev,source,target,expected,offset,limit,read_db,source_scope='all'):
    check(0<=offset<=1024 and 1<=limit<=100 and len(expected)<=64,'invalid popup selection')
    if expected:w.unique([x.action for x in expected])
    for selected in (source,target):
        if selected is not None:w.unique([selected])
    with store.editor_lock():
        h=w.active(rev)
        with n.scratch(n.directory(rev),h['files']) as job:
            with read_db(next(n.directory(job).glob('*.fdb'))) as q:
                rows=popup_inventory(q)
    return dict(revision=rev,**popup_summary(rows,expected,source,target,offset,limit,source_scope))
