"""Static preflight over stdio. Only bundled recipes or bounded JSON from stdin."""
import argparse,asyncio,hashlib,json,sys
from collections import Counter
from client import connect,here
from screen_demo import explain

SEVERITY={'error':'Ошибка','warning':'Предупреждение','deferred':'Проверит C#'}
STATE={'errors':'Обнаружены ошибки','warnings':'Есть предупреждения',
       'incomplete':'Остались отложенные проверки','clear':'Статических замечаний нет'}


def require(ok):
    if not ok:raise ValueError('Несогласованные данные статической проверки')


def unique(pairs):
    obj=dict(pairs)
    if len(obj)!=len(pairs):raise ValueError('В JSON повторяется ключ')
    return obj


def parse(raw):
    if len(raw)>524288:raise ValueError('Предел входного файла 512 КиБ')
    obj=json.loads(raw.decode('utf-8-sig'),object_pairs_hook=unique)
    if isinstance(obj,dict) and set(obj)=={'steps'}:obj=obj['steps']
    if not isinstance(obj,list) or not 1<=len(obj)<=64 or not all(isinstance(v,dict) for v in obj):
        raise ValueError('Нужен массив из 1–64 шагов или объект с единственным полем steps')
    json.dumps(obj,allow_nan=False)
    return obj


async def collect(call,steps,revision=None,expected_revision=None,limit=50):
    request=dict(steps=steps,revision=revision,expected_revision=expected_revision,limit=limit)
    signature=hashlib.sha256(json.dumps(steps,sort_keys=True,separators=(',',':'),ensure_ascii=False,
                                      allow_nan=False).encode('utf8')).hexdigest()
    rows=[]
    first=None
    while True:
        page=await call('demo_validate_steps',offset=len(rows),**request)
        require(page['check']=='static' and page['requires_plan'] is True and page['schema_version']==1)
        require(page['offset']==len(rows) and len(page['results'])<=limit)
        require(page['steps_sha256']==signature and page['summary']['steps']==len(steps))
        require(page['revision']==(revision if revision is not None else page['current']))
        if expected_revision is not None:require(page['current']==expected_revision)
        info={k:v for k,v in page.items() if k not in ('results','offset','next_offset')}
        if first is None:
            first=info
            request.update(report_id=page['report_id'],expected_revision=page['current'],revision=page['revision'])
        require(info==first)
        rows.extend(page['results'])
        if page['next_offset'] is None:break
        require(page['results'] and page['next_offset']==len(rows)<page['total'])
    summary=first['summary']
    require(len(rows)==first['total']==summary['errors']+summary['warnings']+summary['deferred'])
    counts=Counter(r['severity'] for r in rows)
    require(all(counts[k]==summary[v] for k,v in [('error','errors'),('warning','warnings'),('deferred','deferred')]))
    require(dict(Counter(r['code'] for r in rows))==summary['by_code'])
    require(all(1<=r['step']<=len(steps) and r['severity'] in SEVERITY for r in rows))
    return dict(**first,results=rows)


def render(data):
    s=data['summary']
    lines=[f"{STATE[s['status']]} · ревизия {data['revision']}",
           f"Шагов {s['steps']} · ошибок {s['errors']} · предупреждений {s['warnings']} · отложено {s['deferred']}"]
    for row in sorted(data['results'],key=lambda r:list(SEVERITY).index(r['severity'])):
        step=f"Шаг {row['step']} ({row['op'] or '?'})"
        details=json.dumps(row['details'],ensure_ascii=False) if row['details'] else ''
        path=' · '+' / '.join(row['path']) if row['path'] else ''
        lines.append(f"{step} · {SEVERITY[row['severity']]} · {row['code']}{path}")
        lines.append(f"  {row['message']} {details}".rstrip())
    lines.append('Статическая проверка. Для проверки в адаптере C# нужен отдельный demo_plan.')
    return '\n'.join(lines)


def exit_code(report):
    return 2 if report['summary']['errors'] else 4 if report['summary']['deferred'] else 0


class Parser(argparse.ArgumentParser):
    def error(self,message):
        self.print_usage(sys.stderr)
        self.exit(3,f'{self.prog}: {message}\n')


async def main():
    p=Parser(description='Static offline Examples step validation')
    origin=p.add_mutually_exclusive_group(required=True)
    origin.add_argument('--scenario',choices=['station','reserve'])
    origin.add_argument('--stdin',action='store_true',help='Read UTF-8 JSON containing only steps')
    p.add_argument('--revision')
    p.add_argument('--expected-revision')
    p.add_argument('--json',action='store_true')
    args=p.parse_args()
    if args.stdin:
        if sys.stdin.isatty():p.error('Pipe a JSON batch to stdin')
        steps=parse(sys.stdin.buffer.read(524289))
    else:
        sys.path.insert(0,str(here.parents[1]/'outputs'))
        from demo_scenarios import read_spec
        meta,steps=read_spec(here,args.scenario)
    async with connect() as (_,call):
        if args.scenario:
            require(meta in (await call('demo_scenarios'))['scenarios'])
        report=await collect(call,steps,args.revision,args.expected_revision)
    if not sys.stdout.isatty():sys.stdout.reconfigure(encoding='utf8')
    print(json.dumps(report,ensure_ascii=False,indent=2) if args.json else render(report))
    return exit_code(report)


if __name__=='__main__':
    try:code=asyncio.run(main())
    except Exception as exc:
        print('Проверка не завершена. '+explain(exc),file=sys.stderr)
        code=3
    raise SystemExit(code)
