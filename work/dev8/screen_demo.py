"""Read-only screen inspection via stdio and a standalone, passive HTML report."""
import argparse,asyncio,html,json,math,os,re,sys,tempfile
from pathlib import Path
from uuid import uuid4
from client import connect,here


def require(condition,message='Inconsistent screen report'):
    if not condition:raise ValueError(message)


async def collect(call,revision=None,expected_revision=None,limit=50):
    """Pin both the active head and selected snapshot, including all pages."""
    status=await call('demo_status')
    head=status['revision']
    require(expected_revision is None or head==expected_revision,'Stale revision')
    rev=head if revision is None else revision
    args=dict(expected_revision=head,revision=rev)
    meta=await call('demo_revision',section='overview',**args)
    require(meta['revision']==rev and meta['current']==head and meta['section']=='overview')
    if rev==head:require(meta['sha256']==status['sha256'])
    async def pages(tool,total,**kwargs):
        records=[]
        first=None
        while True:
            page=await call(tool,offset=len(records),limit=limit,**args,**kwargs)
            require(all(page[k]==meta[k] for k in ('sha256','revision','current','version','project')))
            require(page['offset']==len(records) and page['total']==total and len(page['results'])<=limit)
            fields={k:v for k,v in page.items() if k not in ('results','offset','next_offset')}
            if first is None:
                first=fields
                if tool=='demo_screen':
                    require(page['schema_version']==1 and not page['connected_only'])
                    kwargs['report_id']=page['report_id']
                else:require(page['section']=='items')
            require(first==fields)
            records.extend(page['results'])
            if page['next_offset'] is None:break
            require(page['results'] and page['next_offset']==len(records)<total,'Invalid pagination')
        require(len(records)==total)
        return first,records
    _,items=await pages('demo_revision',meta['total_items'],section='items')
    windows=[]
    for screen in (i for i in items if i['kind']=='screen'):
        elements=[i for i in items if i['kind']=='element' and i['parent_id']==screen['id']]
        info,rows=await pages('demo_screen',len(elements),item_id=screen['id'])
        require(info['screen']==screen and [r['element'] for r in rows]==sorted(elements,key=lambda x:(x['z'],x['id'])))
        windows.append(dict(screen=screen,summary=info['summary'],rows=rows))
    require(len(windows)==meta['counts'].get('screen',0))
    require(sum(len(w['rows']) for w in windows)==meta['counts'].get('element',0))
    for key in ('binding','command'):
        require(sum(w['summary'][key+'s'] for w in windows)==meta['links'].get(key,0))
    require(status==await call('demo_status'),'Active snapshot changed')
    windows.sort(key=lambda window:not window['screen']['startup'])
    return dict(overview=meta,windows=windows)


def esc(text):
    require(isinstance(text,str) and len(text)<=8192 and not re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f]',text),'Invalid text')
    return html.escape(text,quote=True)


def path_text(item):
    return ' / '.join(esc(v) for v in item['path'])


def ident(value):
    require(type(value)==int and 0<value<2**63,'Invalid item ID')
    return value


def dimension(value,low=0):
    require(type(value) in (int,float) and low<=value<=100000 and math.isfinite(value),'Invalid geometry')
    return value


def paint(value):
    require(isinstance(value,str) and re.fullmatch(r'#[a-fA-F0-9]{6}(?:[a-fA-F0-9]{2})?',value),'Invalid ARGB color')
    alpha=int(value[1:3],16)/255 if len(value)==9 else 1
    return f'fill="#{value[-6:]}" fill-opacity="{alpha:.3f}"'


def binding_label(edge,element,kind):
    ident(edge['id'])
    incoming=kind=='binding'
    target=edge['target' if incoming else 'source']
    param=edge['source' if incoming else 'target']
    require(edge['kind']==kind and ident(target['id'])==element['id'] and target['path']==element['path'])
    require(target['kind']=='element' and param['kind']=='parameter')
    pin=ident(target['pin_id'])
    prop=target['property']
    tag={'Designer.Layer.IsVisible':'Видимость','Designer.Font.Text':'Текст',
         'Designer.Layout.IsChecked':{'momentary':'Нажатие','toggle':'Фиксация'}.get(edge.get('button_action'),'Команда')}.get(prop,'Свойство')
    flow='Вход' if incoming else 'Выход'
    return (f'<div class="flow {kind}" data-flow="{edge["id"]}"><b>{flow} · {tag}</b> '
            f'{path_text(param)} <small>{esc(param.get("data_type") or "—")} · ID {ident(param["id"])}'
            f' · {esc(prop)} · вывод {pin}</small></div>')


def graphic(row,w,h):
    g=row['element']
    i=ident(g['id'])
    n=ident(row['number'])
    z=dimension(g['z'],-100000)
    x,y=dimension(g['x'],-100000),dimension(g['y'],-100000)
    width,height=dimension(g['width'],0.01),dimension(g['height'],0.01)
    outside=x<0 or y<0 or x+width>w or y+height>h
    shape=esc(g['template'])
    label=esc(g.get('text',''))
    fill=paint(g['fill'])
    font=dimension(g['font_size'] if g.get('font_size') is not None else 14,1)
    ink=paint(g['color'] if g.get('color') is not None else '#102B42')
    cx,cy=x+width/2,y+height/2
    linked=bool(row['bindings'] or row['commands'])
    name=esc(g['name'])
    details=''.join(binding_label(e,g,k) for k in ('binding','command') for e in row[k+'s'])
    title=f'{n} · {name} · {shape}'
    box=f'x="{x}" y="{y}" width="{width}" height="{height}"'
    if g['template']=='Овал':
        draw=f'<ellipse cx="{cx}" cy="{cy}" rx="{width/2}" ry="{height/2}" {fill}/>'
    else:
        draw=f'<rect {box} {fill}/>'
    if label:
        # Bound the label to the stored geometry. This is not a font metrics engine.
        px=min(font,height*.76,(width-2 if width>2 else width)/max(1,len(g['text'])*.61))
        draw+=f'<text x="{cx}" y="{cy+px*.34}" font-size="{px:.2f}" text-anchor="middle" {ink}>{label}</text>'
    draw=(f'<a id="g{i}" href="#r{i}"><title>{title}</title>{draw}'
          f'<rect class="focus" {box} fill="none" stroke="none" pointer-events="all"/></a>')
    marker=''
    if linked:
        mx,my=(cx,cy) if shape=='Овал' else (x+width-6,y+4)
        tone='#123F60' if row['commands'] else '#00635E'
        marker=(f'<a href="#r{i}"><title>{title}</title><circle cx="{mx}" cy="{my}" r="10" fill="{tone}" '
                f'stroke="#fff" stroke-width="1.5"/><text x="{mx}" y="{my+3.5}" font-size="10" '
                f'font-weight="bold" text-anchor="middle" fill="#fff">{n}</text></a>')
    desc=f'<small>{label}</small>' if label else ''
    pos=f'{x} × {y} · {width} × {height}'
    alert='<strong>Выход за границы</strong>' if outside else ''
    tr=(f'<tr id="r{i}"><td><a class="num" href="#g{i}">{n}</a></td><td><b>{name}</b>{desc}</td>'
        f'<td>{shape}<small>ID {i} · Z {z}<br/>{pos}</small>{alert}</td><td>{details or "—"}</td></tr>')
    return draw,marker,tr


def section(window,seen):
    s=window['screen']
    i=ident(s['id'])
    require(i not in seen and s['kind']=='screen')
    seen.add(i)
    w,h=dimension(s['width'],1),dimension(s['height'],1)
    color=paint(s['background'])
    heading=path_text(s)
    linked,static,drawings,markers=[],[],[],[]
    commands=bindings=0
    for number,row in enumerate(window['rows'],1):
        g=row['element']
        require(g['parent_id']==i and g['id'] not in seen and g['kind']=='element' and row['number']==number)
        seen.add(g['id'])
        draw,marker,tr=graphic(row,w,h)
        drawings.append(draw)
        markers.append(marker)
        (linked if marker else static).append(tr)
        commands+=len(row['commands'])
        bindings+=len(row['bindings'])
    require(window['summary']==dict(elements=len(drawings),connected=len(linked),bindings=bindings,commands=commands))
    role=' · Стартовое окно' if s['startup'] else ''
    return f"""<section id="s{i}"><div class="bar"><div><span>Окно {i}{role}</span><h2>{heading}</h2></div>
<div class="size">{w} × {h} px</div></div>
<div class="stats"><span>Элементов <b>{len(drawings)}</b></span><span>Привязок <b>{bindings}</b></span><span>Команд <b>{commands}</b></span></div>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="group" aria-label="{heading}" font-family="Arial, sans-serif">
<rect width="{w}" height="{h}" {color}/>{''.join(drawings)}{''.join(markers)}</svg>
<div class="legend"><span>Индикация</span><span>Команда</span>Номер ведёт к строке таблицы. Обратная ссылка подсветит элемент. <a href="#top">Выбрать окно ↑</a></div>
<div class="scroll"><table><caption>Элементы и сигналы</caption><thead><tr><th>№</th><th>Имя и подпись</th><th>Вид и геометрия</th><th>Направление и параметр</th></tr></thead>
<tbody>{''.join(linked+static)}</tbody></table></div><a class="back" href="#top">К списку окон ↑</a></section>"""


CSS="""
*{box-sizing:border-box}body{margin:0;background:#eef3f6;color:#14324a;font:15px/1.48 'Segoe UI',Arial,sans-serif}
main{max-width:1152px;margin:auto;padding:34px 3%}header,section{background:white;padding:28px;border:1px solid #d6e0e7;border-radius:14px;margin-bottom:24px}
header{border-top:5px solid #007672}h1,h2,p{margin:6px 0 14px}h1{font-size:30px;line-height:1.2}h2{font-size:23px}
header>span,.bar span{font-size:12px;letter-spacing:1px;font-weight:700;text-transform:uppercase;color:#00635e}
a{color:#095978;text-decoration-thickness:1px;text-underline-offset:3px}nav,.stats,.legend,.bar{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
nav a,.num,.stats span{display:inline-block;border-radius:6px;background:#edf4f6;padding:6px 12px;font-weight:600}
.bar{justify-content:space-between}.stats span{font-weight:400}.stats b{margin-left:6px}.size,small{color:#49657a;font-variant-numeric:tabular-nums}
svg{display:block;max-width:100%;height:auto;margin:20px auto 15px;outline:1px solid #c8d7e0}
svg a:hover .focus,svg a:target .focus,svg a:focus .focus{stroke:#ffac19;stroke-width:4;fill:#ffb113;fill-opacity:.16}
.legend{font-size:13px;color:#455d71}.legend span:before{content:'';display:inline-block;width:11px;height:11px;border-radius:50%;background:#00635e;margin-right:5px}
.legend span+span:before{background:#123f60}.scroll{overflow:auto}table{width:100%;border-collapse:collapse;font-size:14px;min-width:740px}
caption{text-align:left;font-size:19px;font-weight:650;padding:25px 0 10px}td,th{padding:12px 9px;text-align:left;vertical-align:top;border-bottom:1px solid #dde7ec}
th{background:#15364e;color:white;font-weight:600}td:first-child{width:54px}.num{min-width:42px;text-align:center}
td:nth-child(2){width:21%}td:nth-child(3){width:23%}td,small{overflow-wrap:anywhere}small{display:block;font-size:12.5px;margin:3px 0}
tbody tr:nth-child(even){background:#f7fafc}tbody tr:target{background:#ffeac1;outline:2px solid #f1a71e;outline-offset:-2px}
.binding b{color:#00635e}.command b{color:#123f60}.flow+.flow{margin-top:8px}.back{display:inline-block;margin-top:20px}strong{color:#9d3239}
.draft{border-top-color:#bf6a0f;background:#fffdf7}.draft>span,.draft strong{color:#804608}.draft .stats{margin:14px 0}
details{margin:14px 0;padding:12px 16px;background:#fff1cf;border-radius:8px}summary{cursor:pointer;font-weight:650}
@media(max-width:680px){main{padding:12px}header,section{padding:14px}h1{font-size:25px}}
@media print{body,main{background:white;padding:0}section{break-before:page}tr,svg{break-inside:avoid}.scroll{overflow:visible}table{min-width:0}th{background:white;color:#14324a}}
"""


def exact_revision(value):
    return isinstance(value,str) and re.fullmatch('baseline|[0-9a-f]{32}',value)


def digest(value):
    return isinstance(value,str) and re.fullmatch('[0-9a-f]{64}',value)


def from_plan(scenario,raw):
    require(len(raw)<=131072,'Preview too large')
    p=json.loads(raw.decode('utf-8-sig'))
    require(isinstance(p,dict) and p.get('project')=='demo' and p.get('status')=='preview'
            and p.get('scenario')==scenario and p.get('verified') is True,'Expected a matching scenario plan')
    require(exact_revision(p.get('revision')) and exact_revision(p.get('current'))
            and p.get('historical') is (p['current']!=p['revision']),'Invalid plan origin')
    require(digest(p.get('plan_id')) and digest(p.get('content_id'))
            and isinstance(p.get('diff_summary'),dict) and p['content_id']==p['diff_summary'].get('content_id'),
            'Invalid plan checksums')
    return dict(scenario=scenario,source_revision=p['revision'],expected_revision=p['current'],
                plan_id=p['plan_id'],expected_content_id=p['content_id'])


async def preview(call,request):
    report=await call('demo_preview_screen',**request)
    require(report['scenario']==request['scenario'])
    for key,field in [('source_revision','source_revision'),('expected_revision','current'),
                      ('expected_content_id','content_id')]:
        if request.get(key) is not None:require(request[key]==report[field])
    return report


def preview_header(data):
    require(data['project']=='demo' and data['verified'] is True and data['schema_version']==1)
    rev=data['source_revision']
    require(exact_revision(rev) and exact_revision(data['current']))
    require(data['historical'] is (rev!=data['current']))
    require(digest(data['source_sha256']) and digest(data['content_id']))
    require(data['content_id']==data['diff_summary']['content_id'])
    scenario=data['scenario']
    require(scenario in ('station','reserve'))
    origin='историческая копия' if data['historical'] else 'активная копия на момент проверки'
    labels={'create':'Создание','extend':'Дополнение','unchanged':'Без изменений',
            'disable_execution':'Отключение исполнения'}
    ops={'object':'Объект','group':'Группа','instance':'Экземпляр','screen':'Окно',
         'bind':'Индикация','commands':'Команды','startup':'Стартовое окно','isolate_example':'Штатный пример'}
    lines=[]
    for step in data['plan']:
        action=labels[step['action']]
        op=esc(ops.get(step['op'],step['op']))
        location=path_text(step) or path_text(data['window']['screen'])
        lines.append(f'<li>{op} · {location} <b>— {action}</b></li>')
    require(sum(s['action']!='unchanged' for s in data['plan'])==data['changed_steps'])
    lint=data['lint_summary']
    effects=''.join('<p><b>'+('Изменится' if e['will_change'] else 'Уже выполнено')+
                    '</b> · '+esc(e['description'])+'</p>' for e in data['effects'])
    notice='<strong>Есть ошибки мнемосхем. Сохранение сценария заблокировано.</strong>' if lint['errors'] else ''
    issues=''.join('<li>'+esc(json.dumps(issue,ensure_ascii=False))+'</li>' for issue in data['lint_sample'])
    issues='<ul>'+issues+'</ul>' if issues else ''
    if data['lint_truncated']:issues+='<p>Показаны первые пять замечаний.</p>'
    return f"""<span>MasterSCADA 4D · Examples · {scenario}</span>
<h1>Предпросмотр мнемосхемы</h1>
<p>Проект не изменён. Показано одно окно после проверки сценария на временной копии.
Числовые ID относятся только к этой проверке.</p>
<div class="stats"><span>Версия {esc(str(data['source_version']))} → {esc(str(data['candidate_version']))}</span>
<span>Изменено шагов <b>{dimension(data['changed_steps'])} из {len(lines)}</b></span>
<span>Изменений в проекте <b>{dimension(data['diff_summary']['total'])}</b></span>
<span>Ошибок <b>{dimension(lint['errors'])}</b> · Предупреждений <b>{dimension(lint['warnings'])}</b></span></div>
{notice}{effects}{issues}
<details><summary>План и контрольные суммы</summary><ol>{''.join(lines)}</ol>
<small>Исходная ревизия {rev} · {origin}</small><small>SHA-256 исходного снимка {data['source_sha256']}</small>
<small>Хеш изменений проекта (content_id) {data['content_id']}</small></details>"""


def render(data):
    draft=data.get('status')=='screen_preview'
    if draft:
        header=preview_header(data)
        title='Предпросмотр · '+data['scenario']
        data=dict(overview=dict(revision=data['source_revision'],sha256=data['source_sha256']),windows=[data['window']])
    meta=data['overview']
    rev=meta['revision']
    require(re.fullmatch(r'baseline|[a-f0-9]{32}',rev) and re.fullmatch(r'[a-f0-9]{64}',meta['sha256']))
    require(data['windows'],'No screens in this revision')
    seen=set()
    body=''.join(section(window,seen) for window in data['windows'])
    nav=''.join(f'<a href="#s{w["screen"]["id"]}">{path_text(w["screen"])}</a>' for w in data['windows'])
    if not draft:
        title='Мнемосхемы · Examples · '+rev[:8]
        header=f"""<span>MasterSCADA 4D · Examples · Проект {esc(str(meta['version']))}</span>
<h1>Мнемосхемы и привязки</h1><small>Ревизия {rev} · SHA-256 {meta['sha256']}</small>"""
    return f"""<!DOCTYPE html>
<html lang="ru"><head><meta charset="utf-8"/><meta name="viewport" content="width=device-width, initial-scale=1"/>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"/>
<title>{title}</title><style>{CSS}</style></head>
<body><main id="top"><header class="{'draft' if draft else 'saved'}">{header}
<p>Все слои показаны одновременно. Цвета и подписи взяты из проекта. Состояния оборудования не вычисляются. Кнопки ведут только к описанию связей.</p>
<nav>{nav}</nav></header>
{body}</main></body></html>
"""


def save(data,root):
    content=render(data)
    root.mkdir(exist_ok=True)
    require(root.resolve()==root,'Unexpected export path')
    label=('preview-'+data['scenario']+'-'+data['source_revision'] if data.get('status')=='screen_preview'
           else 'screens-'+data['overview']['revision'])
    dest=root/(label+'-'+uuid4().hex[:10])
    require(not os.path.lexists(dest),'Export already exists')
    with tempfile.TemporaryDirectory(dir=root) as temp:
        html_file=Path(temp)/'screens.html'
        with html_file.open('x',encoding='utf8',newline='\n') as f:f.write(content)
        os.rename(temp,dest)
    return dest/'screens.html'


async def main():
    parser=argparse.ArgumentParser(description='Export local offline Examples screens')
    parser.add_argument('--revision',help='Committed revision ID, defaults to the active snapshot')
    parser.add_argument('--expected-revision',help='Fail if the active head has changed')
    parser.add_argument('--preview',choices=['station','reserve'],help='Inspect a scenario without saving a revision')
    parser.add_argument('--plan-stdin',action='store_true',help='Require the exact reviewed plan via UTF-8 stdin')
    args=parser.parse_args()
    if args.plan_stdin:
        if not args.preview or args.revision or args.expected_revision or sys.stdin.isatty():
            parser.error('--plan-stdin requires --preview, piped JSON and no explicit revisions')
        request=from_plan(args.preview,sys.stdin.buffer.read(131073))
    elif args.preview:
        request=dict(scenario=args.preview,source_revision=args.revision,expected_revision=args.expected_revision)
    async with connect() as (_,call):
        if args.preview:data=await preview(call,request)
        else:data=await collect(call,args.revision,args.expected_revision)
    print(save(data,here/'exports'))


def explain(exc):
    if isinstance(exc,BaseExceptionGroup):return explain(exc.exceptions[0])
    text=str(exc)
    for key,msg in [('Stale revision','Активная ревизия изменилась. Получите новый план.'),
                    ('Stale plan','План относится к другой ревизии или сценарию.'),
                    ('Content mismatch','Изменения отличаются от проверенного плана.'),
                    ('committed demo history','Нет такой ревизии в истории Examples.'),
                    ('No screens','В выбранной ревизии нет мнемосхем.'),
                    ('Expected a matching','Ожидается JSON проверенного плана выбранного сценария.')]:
        if key in text:return msg
    if isinstance(exc,json.JSONDecodeError):return 'Некорректный JSON плана.'
    return text[:280] or type(exc).__name__


if __name__=='__main__':
    try:asyncio.run(main())
    except Exception as exc:
        print('Отчёт не создан. '+explain(exc),file=sys.stderr)
        raise SystemExit(2)
