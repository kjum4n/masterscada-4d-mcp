"""Build a local report from demo_trace or demo_equipment_io via MCP stdio."""
import argparse,asyncio,json,os,tempfile
from pathlib import Path
from uuid import uuid4
from client import connect,here
from lint_demo import md

NAMES={'command':'Команда','binding':'Индикация','read_value':'ReadValue'}
DIRECTIONS={'incoming':'К узлу','outgoing':'От узла','both':'К узлу и от узла'}
PINS={'Designer.Layout.IsChecked':'Нажатие','Designer.Layer.IsVisible':'Видимость',
      'Designer.Font.Text':'Текст'}


async def collect(call,*,item_id=None,path=None,revision=None,equipment=False,direction='both',max_depth=8,limit=50):
    head=(await call('demo_status'))['revision']
    rev=revision if revision is not None else head
    tool='demo_equipment_io' if equipment else 'demo_trace'
    report=None
    records={}
    for section in (['connections','parameters'] if equipment else ['connections']):
        rows=[]
        options=dict(section=section) if equipment else dict(direction=direction,max_depth=max_depth)
        token=None
        while True:
            page=await call(tool,item_id=item_id,path=path,revision=rev,expected_revision=head,
                            report_id=token,offset=len(rows),limit=limit,**options)
            meta={k:page[k] for k in ('schema_version','current','revision','sha256','version','summary','root')}
            if report is None:report=meta
            if token is None:token=page['report_id']
            if (page['schema_version']!=1 or head!=page['current'] or rev!=page['revision'] or
                meta!=report or token!=page['report_id'] or len(rows)!=page['offset'] or
                any(page[k]!=v for k,v in options.items()) or page['total']!=report['summary'][section]):
                raise RuntimeError('Inconsistent flow report')
            rows.extend(page['results'])
            if page['next_offset'] is None:break
            if not page['results'] or page['next_offset']!=len(rows):
                raise RuntimeError('Invalid flow report page')
        if len(rows)!=page['total']:raise RuntimeError('Incomplete flow report')
        records[section]=rows
    return dict(**report,tool=tool,**records,**({} if equipment else options))


def endpoint(pin):
    text=' / '.join(pin['path'])
    if pin['kind']=='parameter':
        text+=' · '+(pin.get('data_type') or 'тип не указан')
    if pin.get('property'):
        text+=' · '+PINS.get(pin['property'],pin['property'])
    return md(text)


def markdown(report):
    equipment=report['tool']=='demo_equipment_io'
    title='Связи оборудования' if equipment else 'Трассировка сигнала'
    root=report['root']
    summary=report['summary']
    lines=['# '+title,'','**'+endpoint(root)+'**','',
           f"Examples · версия {report['version']} · ID {root['id']}",
           '',f"Ревизия `{report['revision']}`",'']
    if equipment:
        lines.extend([f"Шаблон — {md(root.get('template') or 'не указан')}. "
                      f"Параметров — {summary['parameters']}, из них со связями — {summary['connected_parameters']}. "
                      f"Окон — {summary['screens']}.",''])
    else:
        lines.extend([DIRECTIONS[report['direction']]+f". Глубина поиска — {report['max_depth']}.",''])
        if summary['depth_limited']:lines.extend(['**Достигнут предел глубины. За ним есть другие связи.**',''])
        if summary['cycle_detected']:lines.extend(['**В показанных связях ReadValue обнаружен цикл.**',''])
    counts=summary['by_kind']
    lines.extend([f"Связей — {summary['connections']}. Команд — {counts['command']}, "
                  f"привязок индикации — {counts['binding']}, ReadValue — {counts['read_value']}.",''])
    if report['connections']:
        lines.extend(['| Вид | Источник | Получатель | '+('ID связи' if equipment else 'Направление и шаг')+' |',
                      '|---|---|---|---|'])
        for row in report['connections']:
            kind=NAMES[row['kind']]
            if row.get('button_action')=='toggle':kind+=' · с фиксацией'
            if row.get('button_action')=='momentary':kind+=' · без фиксации'
            last=str(row['id'] or '—') if equipment else ', '.join(
                DIRECTIONS[step['direction']]+' '+str(step['depth']) for step in row['reached_via'])
            lines.append('| '+kind+' | '+endpoint(row['source'])+' | '+endpoint(row['target'])+' | '+last+' |')
        lines.append('')
    if equipment:
        lines.extend(['## Параметры экземпляра','','| Путь в экземпляре | Тип | Входящих | Исходящих |',
                      '|---|---|---:|---:|'])
        for row in report['parameters']:
            relative=' / '.join(row['path'][len(root['path']):])
            lines.append(f"| {md(relative)} | {md(row.get('data_type') or '—')} | {row['incoming']} | {row['outgoing']} |")
        lines.append('')
    lines.extend(['Отчёт показывает сохранённые привязки в проекте. Внутренние алгоритмы библиотек, '
                  'текущие значения и фактическая реакция оборудования не проверялись.',
                  '',f"SHA-256 снимка `{report['sha256']}`",''])
    return '\n'.join(lines)


def save(report,root):
    root.mkdir(exist_ok=True)
    if root.resolve()!=root:raise RuntimeError('Unexpected export path')
    dest=root/('flows-'+uuid4().hex)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        folder=Path(tmp)
        (folder/'flows.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
        (folder/'flows.md').write_text(markdown(report),encoding='utf8')
        os.rename(folder,dest)
    return dest


async def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--revision')
    parser.add_argument('--equipment',action='store_true')
    target=parser.add_mutually_exclusive_group(required=True)
    target.add_argument('--id',type=int,dest='item_id')
    target.add_argument('--path',nargs='+')
    parser.add_argument('--direction',choices=['incoming','outgoing','both'])
    parser.add_argument('--max-depth',type=int)
    args=parser.parse_args()
    if args.equipment and (args.direction is not None or args.max_depth is not None):
        parser.error('Equipment reports include all direct flows. Omit --direction and --max-depth.')
    if args.direction is None:args.direction='both'
    if args.max_depth is None:args.max_depth=8
    async with connect() as (_,call):
        report=await collect(call,**vars(args))
    print(json.dumps(report['summary'],ensure_ascii=False))
    print(save(report,here/'exports'))


if __name__=='__main__':asyncio.run(main())
