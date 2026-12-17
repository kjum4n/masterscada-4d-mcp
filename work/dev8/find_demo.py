"""Search an offline Examples snapshot through stdio, with no project writes."""
import argparse,asyncio,json,sys
from client import connect
from export_demo import select,pages,verify_header


def arguments(argv=None):
    p=argparse.ArgumentParser(description='Поиск в копии Examples. Пути задавайте отдельными именами от «Объекты».')
    p.add_argument('--revision',help='Сохранённая ревизия или baseline')
    p.add_argument('--expected-revision',help='Ожидаемая текущая ревизия')
    p.add_argument('--query',default='')
    p.add_argument('--kind',choices=['object','group','instance','parameter','screen','element'])
    p.add_argument('--prefix',nargs='+')
    p.add_argument('--id',type=int,help='Карточка по ID или фильтр связей')
    p.add_argument('--connections',choices=['all','command','binding','read_value'])
    p.add_argument('--source-prefix',nargs='+')
    p.add_argument('--target-prefix',nargs='+')
    p.add_argument('--direction',choices=['incoming','outgoing','both'],default='both')
    p.add_argument('--json',action='store_true')
    a=p.parse_args(argv)
    if (a.connections or a.id is not None) and (a.query or a.kind or a.prefix):
        p.error('Фильтры поиска по имени, типу и пути несовместимы с ID и выборкой связей')
    if not a.connections and (a.source_prefix or a.target_prefix or a.direction!='both'):
        p.error('Для фильтров связей укажите --connections')
    if a.direction!='both' and a.id is None:p.error('Для направления нужен --id')
    return a


async def search(call,a):
    summary,opts=await select(call,a.revision,a.expected_revision)
    meta={k:summary[k] for k in ('project','revision','sha256','version')}
    meta['current']=opts['expected_revision']
    if a.connections:
        opts.update(kind=None if a.connections=='all' else a.connections,item_id=a.id,direction=a.direction,
                    source_prefix=a.source_prefix,target_prefix=a.target_prefix)
        tool='demo_connections'
    elif a.id is not None:
        detail=await call('demo_inspect',item_id=a.id,**opts)
        verify_header(summary,detail)
        return dict(meta,tool='demo_inspect',**{k:detail[k] for k in ('item','incoming','outgoing','children')})
    else:
        opts.update(query=a.query,kind=a.kind,prefix=a.prefix)
        tool='demo_find'
    rows=await pages(call,tool,summary,opts,50)
    return dict(meta,tool=tool,total=len(rows),results=rows)


def render(report):
    def path(r):
        prop=' ['+r['property']+']' if 'property' in r else ''
        return f"#{r['id']} "+' / '.join(r['path'])+prop
    lines=[f"Снимок {report['revision']} (v{report['version']})   Текущий {report['current']}"]
    if 'item' in report:
        lines.append(json.dumps(report['item'],ensure_ascii=False,indent=2))
        lines.append(f"Дочерних {report['children']}  Входящих {report['incoming']}  Исходящих {report['outgoing']}")
    else:
        lines.append(f"Найдено {report['total']}")
        for r in report['results']:
            desc=path(r['source'])+' → '+path(r['target']) if 'source' in r else path(r)
            lines.append(r['kind']+'  '+desc)
    return '\n'.join(lines)


async def main():
    args=arguments()
    async with connect() as (_,call):report=await search(call,args)
    print(json.dumps(report,ensure_ascii=False,indent=2) if args.json else render(report))


if __name__=='__main__':
    try:asyncio.run(main())
    except Exception as exc:
        while isinstance(exc,BaseExceptionGroup):exc=exc.exceptions[0]
        print('Поиск не выполнен.',str(exc)[:250],file=sys.stderr)
        sys.exit(3)
