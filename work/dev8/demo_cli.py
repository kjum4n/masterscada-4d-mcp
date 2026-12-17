"""Local Examples helper, all project operations go through MCP stdio."""
import argparse,asyncio,json
from client import connect,here


async def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('command',choices=['status','plan','apply','compile','overview','history','rollback-preview','rollback'])
    parser.add_argument('--revision')
    parser.add_argument('--plan-id')
    parser.add_argument('--restore-sha256',help='Pin the parent digest reported by rollback-preview')
    parser.add_argument('--content-id')
    parser.add_argument('--lint-policy',choices=['off','errors','warnings'],default='off')
    parser.add_argument('--example',choices=['example','reserve'],default='example')
    a=parser.parse_args()
    if a.command in ('rollback-preview','rollback','apply') and not a.revision:
        parser.error('--revision is required')
    if a.restore_sha256 is not None and not a.command.startswith('rollback'):
        parser.error('--restore-sha256 requires rollback-preview or rollback')
    if a.command=='apply' and not a.plan_id:
        parser.error('--plan-id is required')
    async with connect() as (_,call):
        if a.command in ('plan','apply'):
            steps=json.loads((here/(a.example+'.json')).read_text(encoding='utf8'))['steps']
            args=dict(steps=steps,expected_revision=a.revision)
            if a.command=='plan':
                args.update(include_diff=True,include_lint=True)
            else:
                args.update(plan_id=a.plan_id,expected_content_id=a.content_id,lint_policy=a.lint_policy)
            result=await call('demo_'+a.command,**args)
            if a.command=='apply':result.pop('results',None)
        elif a.command.startswith('rollback'):
            result=await call('demo_rollback',expected_revision=a.revision,dry_run=a.command!='rollback',
                              expected_restore_sha256=a.restore_sha256)
        else:
            args={} if a.command in ('history','status') else dict(expected_revision=a.revision)
            result=await call('demo_'+a.command,**args)
    print(json.dumps(result,indent=2,ensure_ascii=False))


if __name__=='__main__':
    try:asyncio.run(main())
    except Exception as exc:
        import sys
        from screen_demo import explain
        reason=explain(exc)
        for key,text in [('Restore digest mismatch','Не совпадает хеш восстанавливаемого снимка. Повторите rollback-preview.'),
                         ('History limit reached','Достигнут предел истории. Новую ревизию сохранить нельзя.'),
                         ('Rollback record','История восстановления повреждена. Проверьте копию через doctor.py --deep.'),
                         ('Baseline has no parent','Исходная ревизия не имеет родительского снимка.')]:
            if key in reason:reason=text
        print('Операция не завершена. '+reason,file=sys.stderr)
        raise SystemExit(1)
