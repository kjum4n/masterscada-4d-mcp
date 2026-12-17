"""Run with Python alone. Optional stdio and overview probes never install anything."""
import argparse,asyncio,json,os,sys
from pathlib import Path

sys.dont_write_bytecode=True
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT/'outputs'))


def failure(code,message,exc):
    return dict(code=code,status='error',message=message,details=dict(reason=type(exc).__name__))


def render(report):
    labels=dict(ok='ОК',error='ОШИБКА',warning='ВНИМАНИЕ',skipped='ПРОПУСК')
    lines=['MasterSCADA MCP '+str(report.get('server_version') or '')+' · '+labels[report['status']]]
    for row in report['checks']:
        lines.append(f"[{labels[row['status']]}] {row['code']} — {row['message']}")
        for key,value in row['details'].items():
            if value is None or value==[]:continue
            info=json.dumps(value,ensure_ascii=False) if isinstance(value,(dict,list)) else str(value)
            lines.append('  '+key+' = '+info)
    return '\n'.join(lines)


async def probe(deep,overview):
    from client import connect
    async with connect() as (session,call):
        tools={t.name:t for t in (await session.list_tools()).tools}
        required={'demo_doctor','demo_overview','demo_scenarios','demo_plan','demo_apply',
                  'demo_diff','demo_validate_steps','demo_preview_screen','demo_check_screen','demo_screen','demo_trace','demo_equipment_io','demo_lint','demo_rollback'}
        if not required.issubset(tools) or not tools['demo_doctor'].annotations.read_only_hint:
            raise RuntimeError('Missing tools')
        report=await call('demo_doctor',deep=deep)
        report['checks'].append(dict(code='STDIO',status='ok',message='Сервер ответил на initialize, tools/list и demo_doctor.',
                                    details=dict(tools=len(tools))))
        if overview and report['status']!='error' and report.get('snapshot'):
            snapshot=report['snapshot']
            try:
                data=await call('demo_overview',expected_revision=snapshot['revision'])
                if data['sha256']!=snapshot['sha256']:raise RuntimeError('Digest mismatch')
                details={k:data[k] for k in ('total_items','total_connections','version')}
            except Exception as exc:
                report['checks'].append(failure('OVERVIEW','Не удалось прочитать состав проверенной ревизии через MCP.',exc))
            else:
                report['checks'].append(dict(code='OVERVIEW',status='ok',message='Состав снимка прочитан через stdio и временную копию Firebird.',details=details))
        else:
            msg='Сначала устраните ошибки подготовки.' if overview else 'Для проверки чтения Firebird добавьте --overview.'
            report['checks'].append(dict(code='OVERVIEW',status='skipped',message=msg,details={}))
        return report


async def diagnose(args):
    try:
        for name in ('demo_doctor.py','demo_package.py'):
            path=ROOT/'outputs'/name
            if not path.is_file() or path.resolve()!=path or path.stat().st_nlink!=1:
                raise FileNotFoundError(name)
        import demo_doctor as doctor
    except Exception as exc:
        return dict(schema_version=1,server_version=None,status='error',snapshot=None,deep=args.deep,
                    counts=dict(error=1,warning=0,ok=0,skipped=0),
                    checks=[failure('BOOTSTRAP_INCOMPLETE','Проверьте outputs/demo_doctor.py и outputs/demo_package.py. Распакуйте полный архив.',exc)]),2
    connection_error=False
    if args.stdio or args.overview:
        try:
            # The standard library preflight does not need the MCP client.
            if not doctor.regular(ROOT,'outputs/masterscada_mcp.py') or not doctor.regular(ROOT,'work/dev8/client.py'):
                raise FileNotFoundError('Missing server or client')
            os.environ['PYTHONDONTWRITEBYTECODE']='1'
            async with asyncio.timeout(180 if args.deep else 90):
                report=await probe(args.deep,args.overview)
            if report['server_version']!=doctor.VERSION:raise RuntimeError('Server version differs')
        except Exception as exc:
            connection_error=True
            report=doctor.inspect_package(deep=args.deep)
            report['checks'].append(failure('STDIO','Проверка stdio не завершена. Проверьте окружение Python и файлы сервера.',exc))
    else:
        store=None
        problem=None
        try:
            import demo_store as store
        except Exception as exc:
            problem=failure('STORE_IMPORT','Модуль чтения истории недоступен. Проверьте файлы пакета и зависимости.',exc)
        report=doctor.inspect_package(store,args.deep)
        if problem:report['checks'].append(problem)
        report['checks'].append(dict(code='STDIO',status='skipped',message='Для проверки запуска добавьте --stdio.',details={}))
    report.update(doctor.summarize(report['checks']))
    return report,3 if connection_error else 2 if report['status']=='error' else 0


def example_config():
    # JSON string quoting also escapes backslashes and double quotes in TOML.
    command=json.dumps(sys.executable,ensure_ascii=False)
    entry=json.dumps(str(ROOT/'outputs'/'masterscada_mcp.py'),ensure_ascii=False)
    return '\n'.join(['[mcp_servers.masterscada_demo]','command = '+command,'args = ['+entry+']',
                      'startup_timeout_sec = 60','tool_timeout_sec = 420',
                      '[mcp_servers.masterscada_demo.env]','PYTHONIOENCODING = "utf-8"'])


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--deep',action='store_true',help='Verify all committed snapshot hashes')
    parser.add_argument('--stdio',action='store_true',help='Probe the bundled stdio MCP server')
    parser.add_argument('--overview',action='store_true',help='Also read the current demo inventory over stdio')
    format_group=parser.add_mutually_exclusive_group()
    format_group.add_argument('--json',action='store_true',help='Print UTF-8 JSON')
    format_group.add_argument('--config-example',action='store_true',help='Print a TOML example only after an stdio check. Does not install it.')
    args=parser.parse_args()
    if args.config_example:args.stdio=True
    report,code=asyncio.run(diagnose(args))
    if not sys.stdout.isatty():sys.stdout.reconfigure(encoding='utf8')
    if args.config_example:
        if code:print(render(report),file=sys.stderr)
        else:print(example_config())
    else:print(json.dumps(report,ensure_ascii=False,indent=2) if args.json else render(report))
    return code


if __name__=='__main__':raise SystemExit(main())
