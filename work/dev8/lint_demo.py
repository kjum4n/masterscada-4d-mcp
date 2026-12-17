"""Collect a pinned demo_lint report via stdio, save JSON and Markdown locally."""
import argparse,asyncio,json,os,tempfile
from pathlib import Path
from uuid import uuid4
from client import connect,here


async def collect(call,revision=None,screen_id=None,limit=50):
    head=(await call('demo_status'))['revision']
    selected=revision if revision is not None else head
    report=None
    rows=[]
    while True:
        page=await call('demo_lint',revision=selected,expected_revision=head,screen_id=screen_id,
                        offset=len(rows),limit=limit,report_id=None if report is None else report['report_id'])
        meta={k:page[k] for k in ('schema_version','current','revision','version','sha256','report_id','screen_id','summary')}
        if report is None:report=meta
        if (meta!=report or page['schema_version']!=1 or page['current']!=head or page['offset']!=len(rows)
            or page['revision']!=selected or page['screen_id']!=screen_id or page['total']!=report['summary']['total']):
            raise RuntimeError('Inconsistent lint report')
        rows.extend(page['results'])
        if page['next_offset'] is None:break
        if not page['results'] or page['next_offset']!=len(rows):raise RuntimeError('Invalid report page')
    summary=report['summary']
    if (len(rows)!=summary['total'] or sum(r['severity']=='error' for r in rows)!=summary['errors'] or
        sum(r['severity']=='warning' for r in rows)!=summary['warnings']):
        raise RuntimeError('Incomplete lint report')
    return dict(**report,issues=rows)


def md(value):
    value=' '.join(str(value).splitlines())
    return ''.join(('\\'+c) if c in r'\|<>[]()*_`#' else c for c in value)


def markdown(report):
    stats=report['summary']
    counts=stats['checked']
    scope='Все окна' if report['screen_id'] is None else 'Окно № '+str(report['screen_id'])
    lines=['# Проверка мнемосхем Examples','',
           f"Версия проекта {report['version']} · {scope}",
           '',f"Ревизия `{report['revision']}`",'',
           f"**Ошибок — {stats['errors']}. Предупреждений — {stats['warnings']}.**",'',
           '| Окна | Элементы | Кнопки | Входные связи | Команды |',
           '|---:|---:|---:|---:|---:|',
           '| '+' | '.join(str(counts[k]) for k in ('screens','elements','buttons','bindings','commands'))+' |','']
    if report['issues']:
        lines.extend(['| Уровень | Код | Путь | ID узла | ID связи | Рекомендация |','|---|---|---|---:|---:|---|'])
        for row in report['issues']:
            path=md(' / '.join(row['path']) or 'Стартовое окно')
            level='Ошибка' if row['severity']=='error' else 'Предупреждение'
            lines.append(f"| {level} | `{row['code']}` | {path} | {row['item_id'] or '—'} | {row['connection_id'] or '—'} | {md(row['recommendation'])} |")
    elif not counts['screens']:
        lines.append('В выбранной ревизии нет окон для проверки.')
    else:
        lines.append('По проверенным правилам замечаний нет.')
    lines.extend(['','Проверка охватывает доступную структуру проекта и поддерживаемые MCP привязки. '
                  'Состояния оборудования и действия кнопок в Runtime не проверяются.',
                  '',f"SHA-256 снимка `{report['sha256']}`",''])
    return '\n'.join(lines)


def save(report,root):
    root.mkdir(exist_ok=True)
    if root.resolve()!=root:raise RuntimeError('Unexpected export path')
    dest=root/('lint-'+uuid4().hex)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        folder=Path(tmp)
        (folder/'lint.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
        (folder/'lint.md').write_text(markdown(report),encoding='utf8')
        os.rename(folder,dest)
    return dest


def exit_code(report,fail_on):
    c=report['summary']
    return 2 if (fail_on=='errors' and c['errors']) or (fail_on=='warnings' and c['total']) else 0


async def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--revision')
    parser.add_argument('--screen-id',type=int)
    parser.add_argument('--fail-on',choices=['off','errors','warnings'],default='errors')
    args=parser.parse_args()
    async with connect() as (_,call):
        report=await collect(call,args.revision,args.screen_id)
    print(json.dumps(report['summary'],ensure_ascii=False))
    print(save(report,here/'exports'))
    return exit_code(report,args.fail_on)


if __name__=='__main__':raise SystemExit(asyncio.run(main()))
