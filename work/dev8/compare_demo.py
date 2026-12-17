"""Download a complete, pinned demo_diff over stdio and save an offline report."""
from collections import Counter
import sys,argparse,asyncio,hashlib,json,os,tempfile
from html import escape
from pathlib import Path
from uuid import uuid4
from client import connect,here

ACTIONS={'added':'Добавлено','removed':'Удалено','modified':'Изменено'}
TYPES={'object':'Объект','instance':'Экземпляр','group':'Группа','element':'Элемент',
       'screen':'Мнемосхема','parameter':'Параметр','binding':'Индикация',
       'command':'Команда','read_value':'Передача значения'}
LABELS={'execution_disabled':'Исполнение отключено','initial_value':'Начальное значение',
        'data_type':'Тип','startup':'Стартовое окно','background':'Фон','template':'Шаблон',
        'text':'Надпись','fill':'Заливка','color':'Цвет текста','font_size':'Размер шрифта',
        'width':'Ширина','height':'Высота','x':'X','y':'Y','z':'Порядок'}
PINS={'Designer.Layout.IsChecked':'Нажатие','Designer.Layer.IsVisible':'Видимость',
      'Designer.Font.Text':'Текст'}


def content_id(rows):
    data=json.dumps(rows,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False)
    return hashlib.sha256(data.encode('utf8')).hexdigest()


def matches(row,section,action,prefix):
    if section!='all' and section!=row['section']:return False
    if action!='all' and action!=row['action']:return False
    if not prefix:return True
    item=row['after'] or row['before']
    paths=[item['path']] if row['section']=='items' else [item[k]['path'] for k in ('source','target')]
    folded=[s.casefold() for s in prefix]
    return any([s.casefold() for s in path[:len(prefix)]]==folded for path in paths)


def verify_rows(rows,summary,global_summary,filters):
    counts={name:dict.fromkeys(ACTIONS,0) for name in ('items','connections')}
    kinds=Counter()
    for row in rows:
        if not matches(row,**filters) or row['kind'] not in TYPES:
            raise RuntimeError('Строка не соответствует фильтру')
        counts[row['section']][row['action']]+=1
        kinds[row['kind']]+=1
    if (len(rows)!=summary['total'] or content_id(rows)!=summary['content_id']
            or dict(kinds)!=summary['by_kind'] or counts!=summary['counts']):
        raise RuntimeError('Не совпадают итоги или SHA-256 выборки')
    totals=global_summary['counts']
    if (sum(sum(c.values()) for c in totals.values())!=global_summary['total']
        or sum(global_summary['by_kind'].values())!=global_summary['total']
        or any(totals[s][k]<n for s,values in counts.items() for k,n in values.items())
        or any(global_summary['by_kind'].get(k,0)<n for k,n in kinds.items())
        or (len(rows)==global_summary['total'] and summary!=global_summary)):
        raise RuntimeError('Выборка противоречит общим итогам')


async def collect(call,before='baseline',after=None,limit=50,*,section='all',action='all',prefix=None,
                  expected_revision=None):
    try:
        return await read_pages(call,before,after,limit,section,action,prefix,expected_revision)
    except (KeyError,AttributeError,TypeError,IndexError) as exc:
        raise RuntimeError('Content verification failed. Неполные или некорректные данные сравнения.') from exc


async def read_pages(call,before,after,limit,section,action,prefix,expected_revision):
    if type(limit) is not int or not 1<=limit<=100:raise ValueError('Размер страницы от 1 до 100')
    status=await call('demo_status')
    head=status['revision']
    if expected_revision is not None and head!=expected_revision:
        raise RuntimeError('Текущая ревизия изменилась. Повторите запрос истории.')
    if after is None:after=head
    filters=dict(section=section,action=action,prefix=prefix or [])
    filtered=bool(section!='all' or action!='all' or prefix)
    rows=[]
    report=None
    while True:
        page=await call('demo_diff',before=before,after=after,expected_revision=head,offset=len(rows),
                        limit=limit,comparison_id=None if report is None else report['comparison_id'],**filters)
        meta={k:v for k,v in page.items() if k not in ('offset','next_offset','results','total')}
        if report is None:report=meta
        if (meta!=report or page['schema_version']!=1 or page['current']!=head or page['offset']!=len(rows)
            or page['before']['revision']!=before or page['after']['revision']!=after
            or page.get('filters')!=(filters if filtered else None)
            or ('selected_summary' in page)!=filtered):
            raise RuntimeError('Несогласованные страницы сравнения')
        for side in ('before','after'):
            ref=page[side]
            if ref['project']!='demo' or (ref['revision']==head and ref['sha256']!=status['sha256']):
                raise RuntimeError('Не совпадает снимок')
        token=content_id([status['server_version'],head,before,page['before']['sha256'],after,
                          page['after']['sha256'],section,action,filters['prefix']])
        if page['comparison_id']!=token:raise RuntimeError('Изменились условия сравнения')
        summary=report.get('selected_summary',report['summary'])
        total=summary['total']
        end=min(total,len(rows)+limit)
        if (total!=page['total'] or len(page['results'])!=end-len(rows)
            or page['next_offset']!=(end if end<total else None)):
            raise RuntimeError('Нарушена последовательность страниц сравнения')
        rows.extend(page['results'])
        if end==total:break
    verify_rows(rows,summary,report['summary'],filters)
    return dict(**report,changes=rows)


def show(value):
    if value is True:return 'Да'
    if value is False:return 'Нет'
    if value is None:return '—'
    return escape(str(value))


def path(item):
    return ' / '.join(map(show,item['path']))


def endpoint(pin):
    prop=pin['property']
    return path(pin)+(f' · {show(PINS.get(prop,prop))}' if prop else '')


def render_row(row):
    old,new=row['before'],row['after']
    item=new or old
    if row['section']=='connections':
        title=endpoint(item['source'])+' → '+endpoint(item['target'])
        detail='По направлению значения'
    elif row['action']=='modified':
        title=path(item)
        detail='<br>'.join(f'{show(LABELS.get(k,k))} &nbsp; {show(old.get(k))} → {show(new.get(k))}' for k in row['fields'])
    else:
        title=path(item)
        detail=' · '.join(show(LABELS[k])+' '+show(item[k]) for k in LABELS if k in item and item[k] is not None)
    return (f'<tr><td class="{row["action"]}">{ACTIONS[row["action"]]}</td>'
            f'<td>{TYPES[row["kind"]]}</td><td>{title}</td><td>{detail}</td></tr>')


def render(report):
    a,b=report['before'],report['after']
    summary=report.get('selected_summary',report['summary'])
    parts=['''<!doctype html><html lang="ru"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>Examples · Сравнение ревизий</title>
<style>
body{font:15px/1.5 system-ui,sans-serif;color:#183148;margin:0;background:#f3f6f8}
main{max-width:1180px;margin:auto;padding:28px}header,details{background:white;padding:24px;margin-bottom:16px;border:1px solid #d6e1e7;border-radius:10px}
h1{font-size:27px;margin:0 0 12px}p{margin:.5em 0}small{color:#476578}
table{width:100%;border-collapse:collapse;text-align:left;table-layout:fixed;margin-top:16px}
td,th{padding:10px 7px;border-bottom:1px solid #dbe4eb;vertical-align:top;overflow-wrap:anywhere}
th{color:#4f6776}th:nth-child(-n+2){width:14%}summary{cursor:pointer;font-weight:650;font-size:18px}
code{overflow-wrap:anywhere}.added{color:#006951}.modified{color:#815600}.removed{color:#a32736}
@media(max-width:680px){main{padding:5px}header,details{padding:10px}table{font-size:12px}th:nth-child(-n+2){width:17%}}
@media print{main{padding:0}tr{break-inside:avoid}details{border:none;padding:0}body{background:white}}
</style><main><header><small>MasterSCADA 4D · Examples · Офлайн</small><h1>Сравнение ревизий</h1>''']
    for label,x in [('До',a),('После',b)]:
        parts.append(f'<p>{label} · проект {show(x["version"])} · <code>{show(x["revision"])}</code></p>')
    overall=report['summary']['total']
    parts.append(f'<p><strong>Всего изменений — {show(overall)}</strong></p>')
    if 'filters' in report:
        flt=report['filters']
        section={'items':'Объекты и мнемосхемы','connections':'Связи','all':'Все разделы'}[flt['section']]
        action=ACTIONS.get(flt['action'],'Все действия')
        prefix=' / '.join(map(show,flt['prefix'])) or 'Все пути'
        parts.append(f'<p>{section} · {action} · {prefix}</p>')
        parts.append(f'<p><strong>По фильтру — {show(summary["total"])} из {show(overall)}</strong></p>')
        if not summary['total']:parts.append('<p>Нет изменений по заданному фильтру.</p>')
    elif not overall:
        parts.append('<p>Выгруженные элементы и связи совпадают.</p>')
    parts.append('<small>Сравнение по точным путям и свойствам. Изменение назначения связи показано удалением и добавлением. Значения параметров начальные.</small></header>')
    for section,label in [('items','Дерево объектов и мнемосхемы'),('connections','Связи')]:
        counts=summary['counts'][section]
        breakdown=' · '.join(ACTIONS[k]+' '+str(counts[k]) for k in ACTIONS)
        parts.append(f'<details open><summary>{label} · {sum(counts.values())}</summary><p>{breakdown}</p>')
        if sum(counts.values()):
            parts.append('<table><thead><tr><th>Изменение</th><th>Тип</th><th>Путь или направление</th><th>Свойства</th></tr></thead><tbody>')
            parts.extend(render_row(r) for r in report['changes'] if r['section']==section)
            parts.append('</tbody></table>')
        parts.append('</details>')
    if 'filters' in report:
        parts.append('<p><small>SHA-256 выборки · <code>'+show(summary['content_id'])+'</code></small></p>')
    parts.append('<small>SHA-256 всех изменений · <code>'+show(report['summary']['content_id'])+'</code></small></main></html>')
    return '\n'.join(parts)


def save(report,root):
    root.mkdir(exist_ok=True)
    if root.resolve()!=root:raise RuntimeError('Unexpected export path')
    dest=root/('diff-'+uuid4().hex)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        folder=Path(tmp)
        (folder/'changes.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
        (folder/'changes.html').write_text(render(report),encoding='utf8')
        os.rename(folder,dest)
    return dest


async def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--before',default='baseline')
    parser.add_argument('--after',help='Default: current revision')
    parser.add_argument('--expected-revision',help='Ожидаемая текущая ревизия')
    parser.add_argument('--section',choices=['all','items','connections'],default='all')
    parser.add_argument('--action',choices=['all',*ACTIONS],default='all')
    parser.add_argument('--prefix',nargs='+',help='Путь от «Объекты», каждый уровень отдельным аргументом')
    parser.add_argument('--json',action='store_true',help='Вывести JSON без сохранения файлов')
    args=parser.parse_args()
    async with connect() as (_,call):
        report=await collect(call,args.before,args.after,section=args.section,action=args.action,
                             prefix=args.prefix,expected_revision=args.expected_revision)
    if not sys.stdout.isatty():sys.stdout.reconfigure(encoding='utf8')
    if args.json:
        print(json.dumps(report,ensure_ascii=False,indent=2))
    else:
        print(json.dumps(report['summary'],ensure_ascii=False))
        if 'filters' in report:
            print('По фильтру',report['selected_summary']['total'],'из',report['summary']['total'])
        print(save(report,here/'exports'))


if __name__=='__main__':
    try:asyncio.run(main())
    except Exception as exc:
        while isinstance(exc,BaseExceptionGroup):exc=exc.exceptions[0]
        print('Сравнение не завершено.',str(exc)[:240],file=sys.stderr)
        sys.exit(3)
