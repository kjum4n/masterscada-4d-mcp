"""Compare a saved Examples window with the built-in design via stdio."""
import argparse,asyncio,html,json,os,sys,tempfile
from pathlib import Path
from uuid import uuid4
from client import connect,here

GROUPS={'screen':'Окно','instances':'Экземпляры','elements':'Элементы',
        'bindings':'Индикация','commands':'Команды'}
STATUS={'match':'Совпадает','missing':'Отсутствует','unexpected':'Лишнее',
        'different':'Расхождение','ambiguous':'Неоднозначно'}
FIELDS={'source':'Источник','target':'Получатель','template':'Шаблон','property':'Свойство',
        'data_type':'Тип','pin':'Вывод','owner':'Владелец параметра','parameter_count':'Параметров по пути',
        'button_action':'Действие кнопки','startup':'Стартовое','startup_count':'Стартовых окон',
        'background':'Фон','x':'X','y':'Y','z':'Z','width':'Ширина','height':'Высота',
        'font_size':'Размер шрифта','color':'Цвет текста','fill':'Заливка','text':'Подпись',
        'count':'Совпадений','sample':'Примеры'}


def require(ok):
    if not ok:raise ValueError('Несогласованные страницы проверки')


async def collect(call,scenario,revision=None,expected_revision=None,limit=50):
    status=await call('demo_status')
    head=status['revision']
    if expected_revision is not None and expected_revision!=head:raise ValueError('Stale revision')
    rev=head if revision is None else revision
    reports=[]
    digest=None
    for name in (['station','reserve'] if scenario=='both' else [scenario]):
        args=dict(scenario=name,revision=rev,expected_revision=head,include_matches=True,limit=limit)
        records=[]
        first=None
        while True:
            page=await call('demo_check_screen',**args,offset=len(records))
            require(page['offset']==len(records) and page['current']==head and page['revision']==rev)
            require(page['scenario']==name and page['project']=='demo' and page['section']=='all')
            require(page['include_matches'] is True and page['schema_version']==1)
            require(len(page['results'])<=limit and page['total']==page['summary']['checked'])
            if digest is None:digest=page['sha256']
            require(page['sha256']==digest and (rev!=head or digest==status['sha256']))
            info={k:v for k,v in page.items() if k not in ('offset','next_offset','results')}
            if first is None:
                first=info
                args['report_id']=page['report_id']
            require(first==info)
            records.extend(page['results'])
            if page['next_offset'] is None:break
            require(page['results'] and page['next_offset']==len(records)<page['total'])
        require(len(records)==first['total']==len({(r['section'],tuple(r['path'])) for r in records}))
        count=sum(r['status']!='match' for r in records)
        require(first['summary']['differences']==count and first['summary']['matches'] is (count==0))
        reports.append(dict(**first,results=records))
    require(status==await call('demo_status'))
    return dict(schema_version=1,revision=rev,current=head,sha256=digest,version=reports[0]['version'],
                checked=sum(r['total'] for r in reports),differences=sum(r['summary']['differences'] for r in reports),
                reports=reports)


def escape(value):
    return html.escape(str(value),quote=True)


def fmt(value):
    if value is None:return '—'
    if isinstance(value,bool):return 'Да' if value else 'Нет'
    if isinstance(value,list) and all(isinstance(v,str) for v in value):
        return ' / '.join(map(escape,value))
    if isinstance(value,(dict,list)):return escape(json.dumps(value,ensure_ascii=False))
    return escape(value)


def describe(row,key):
    value=row[key]
    if value is None:return '—'
    fields=row['fields'] or list(value)
    return '<br/>'.join(f'<b>{escape(FIELDS.get(k,k))}</b> · {fmt(value[k])}' for k in fields if row['fields'] or value[k] is not None)


def discrepancy(row):
    return (f'<tr><td>{GROUPS[row["section"]]}<small>{fmt(row["path"])}</small></td>'
            f'<td>{STATUS[row["status"]]}</td><td>{describe(row,"expected")}</td>'
            f'<td>{describe(row,"actual")}</td></tr>')


def link_row(row):
    value=row['expected']
    source,target=value['source'],value['target']
    action={'toggle':'Фиксация','momentary':'Нажатие'}.get(value.get('button_action'),value['property'])
    return (f'<tr><td>{fmt(source)}</td><td>{fmt(target)}</td><td>{escape(action)}'
            f'<small>{fmt(value["data_type"])}</small></td><td>{STATUS[row["status"]]}</td></tr>')


def table(labels,rows):
    head=''.join('<th>'+escape(label)+'</th>' for label in labels)
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table></div>'


def section(report):
    summary=report['summary']
    state='ok' if summary['matches'] else 'warn'
    caption='Совпадает' if summary['matches'] else 'Расхождений · '+str(summary['differences'])
    cards=[]
    for k,label in GROUPS.items():
        counts=summary['sections'][k]
        cards.append(f'<div>{label}<b>{int(counts["matched"])} / {int(counts["expected"])}</b>'
                     f'<small>В проекте · {int(counts["actual"])}</small></div>')
    rows=report['results']
    body=''
    if not summary['matches']:
        body='<h3>Расхождения</h3>'+table(['Объект','Результат','По сценарию','В проекте'],
            ''.join(discrepancy(row) for row in rows if row['status']!='match'))
    for k in ('commands','bindings'):
        lines=''.join(link_row(row) for row in rows if row['section']==k and row['expected'])
        if lines:body+='<h3>'+GROUPS[k]+' по сценарию</h3>'+table(['Источник','Получатель','Действие или свойство','Результат'],lines)
    return (f'<section class="{state}"><div class="head"><h2>{fmt(report["screen"])}</h2>'
            f'<strong>{escape(caption)}</strong></div><div class="cards">{"".join(cards)}</div>{body}'
            f'<small>Сценарий {escape(report["scenario"])} · SHA-256 {escape(report["scenario_sha256"])}</small></section>')


def render(data):
    body=''.join(section(r) for r in data['reports'])
    return f"""<!DOCTYPE html>
<html lang="ru"><head><meta charset="utf-8"/><meta name="viewport" content="width=device-width, initial-scale=1"/>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"/>
<title>Сверка мнемосхем · Examples</title><style>
body{{margin:0;background:#edf2f5;color:#15344b;font:15px/1.45 'Segoe UI',Arial,sans-serif}}
main{{max-width:1120px;margin:auto;padding:32px 3%}}header,section{{background:white;border:1px solid #d6e2ea;border-radius:12px;margin-bottom:22px;padding:25px}}
header{{background:#16374d;color:white}}header small{{color:#cee3ec}}h1,h2,h3,p{{margin:6px 0 13px}}
small{{display:block;overflow-wrap:anywhere;color:#4c687a;margin-top:6px}}.head,.cards{{display:flex;align-items:center;flex-wrap:wrap;gap:10px}}
.head{{justify-content:space-between}}.cards div{{background:#edf4f6;padding:12px;flex:1;min-width:124px;border-radius:7px}}
.cards b{{display:block;font-size:21px}}strong{{color:#006853}}.warn strong{{color:#993f18}}h3{{margin-top:26px}}
.scroll{{overflow:auto}}table{{width:100%;min-width:620px;border-collapse:collapse;font-size:14px;margin-bottom:16px}}
td,th{{padding:9px;text-align:left;vertical-align:top;border-bottom:1px solid #d7e3ea}}td{{overflow-wrap:anywhere;max-width:320px}}
th{{background:#1c4057;color:white}}tbody tr:nth-child(even){{background:#f6f9fb}}
@media print{{main{{padding:0}}header,th,header small{{background:white;color:#143248}}tr{{break-inside:avoid}}.scroll{{overflow:visible}}}}
</style></head><body><main><header>MasterSCADA 4D · Examples · Проект {escape(data['version'])}
<h1>Сверка мнемосхем</h1><p>Проверено позиций · {int(data['checked'])}　 Расхождений · {int(data['differences'])}</p>
<p>Счётчики показывают число совпадений и ожидаемое количество. Таблицы связей описывают проектные направления.
Состояния оборудования и выполнение команд не проверялись.</p>
<small>Ревизия {escape(data['revision'])} · SHA-256 снимка {escape(data['sha256'])}</small></header>{body}</main></body></html>
"""


def save(data,root):
    payload=render(data)
    root.mkdir(exist_ok=True)
    if root.resolve()!=root:raise ValueError('Unexpected export path')
    target=root/('check-'+uuid4().hex)
    if os.path.lexists(target):raise FileExistsError('Export already exists')
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        for name,value in [('check.html',payload),('check.json',json.dumps(data,ensure_ascii=False,indent=2))]:
            with (Path(tmp)/name).open('x',encoding='utf8',newline='\n') as f:f.write(value)
        os.rename(tmp,target)
    return target


class Parser(argparse.ArgumentParser):
    def error(self,message):
        self.print_usage(sys.stderr)
        self.exit(3,f'{self.prog}: {message}\n')


async def main():
    parser=Parser(description='Offline Examples screen conformance')
    parser.add_argument('scenario',choices=['station','reserve','both'])
    parser.add_argument('--revision')
    parser.add_argument('--expected-revision')
    parser.add_argument('--save',action='store_true',help='Write local standalone HTML and JSON under exports')
    parser.add_argument('--json',action='store_true',help='Print full UTF-8 report')
    args=parser.parse_args()
    async with connect() as (_,call):
        data=await collect(call,args.scenario,args.revision,args.expected_revision)
    if args.save:
        folder=save(data,here/'exports')
        print(folder,file=sys.stderr if args.json else sys.stdout)
    if args.json:
        if not sys.stdout.isatty():sys.stdout.reconfigure(encoding='utf8')
        print(json.dumps(data,ensure_ascii=False,indent=2))
    else:
        for r in data['reports']:
            print(' / '.join(r['screen']),'· проверок',r['total'],'· расхождений',r['summary']['differences'])
            for row in [row for row in r['results'] if row['status']!='match'][:10]:
                print(STATUS[row['status']],GROUPS[row['section']],' / '.join(row['path']),', '.join(row['fields']))
            if r['summary']['differences']>10:print('Остальные расхождения доступны с --save или --json.')
    return 2 if data['differences'] else 0


if __name__=='__main__':
    try:code=asyncio.run(main())
    except Exception as exc:
        from screen_demo import explain
        print('Сверка не завершена. '+explain(exc),file=sys.stderr)
        code=3
    raise SystemExit(code)
