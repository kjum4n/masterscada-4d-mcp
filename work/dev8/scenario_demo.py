"""Create a compact scenario preview or apply the reviewed preview read from stdin."""
import argparse,asyncio,json,sys
from client import connect


def arguments_from_preview(name,plan):
    if not isinstance(plan,dict) or plan.get('project')!='demo' or plan.get('scenario')!=name:
        raise ValueError('Expected a matching Examples scenario preview')
    if plan.get('status')!='preview' or plan.get('verified') is not True:
        raise ValueError('Expected a verified preview')
    if plan.get('historical') is not False or plan.get('can_apply') is not True:
        raise ValueError('Historical or blocked previews cannot be applied')
    if plan.get('lint_policy')!='errors' or plan.get('lint_summary',{}).get('errors')!=0:
        raise ValueError('Fix HMI errors before applying the scenario')
    args=dict(scenario=name,expected_revision=plan['revision'],plan_id=plan['plan_id'],
              expected_content_id=plan['content_id'])
    if args!=plan.get('apply_arguments') or not all(isinstance(v,str) and v for v in args.values()):
        raise ValueError('Inconsistent or missing scenario arguments')
    return args


async def main():
    parser=argparse.ArgumentParser()
    actions=parser.add_subparsers(dest='action',required=True)
    actions.add_parser('list')
    preview=actions.add_parser('plan')
    preview.add_argument('scenario',choices=['station','reserve'])
    preview.add_argument('--revision',help='Guard the active demo revision')
    preview.add_argument('--from-revision',help='Dry run on a committed snapshot')
    apply=actions.add_parser('apply',help='Read the reviewed preview JSON on stdin')
    apply.add_argument('scenario',choices=['station','reserve'])
    args=parser.parse_args()
    request={}
    if args.action=='apply':
        if sys.stdin.isatty():parser.error('Pipe the reviewed preview to stdin')
        try:
            raw=sys.stdin.buffer.read(131073)
            if len(raw)>131072:raise ValueError('Preview too large')
            request=arguments_from_preview(args.scenario,json.loads(raw.decode('utf-8-sig')))
        except (KeyError,ValueError,TypeError,AttributeError) as exc:
            parser.error(str(exc))
    async with connect() as (_,call):
        if args.action=='list':result=await call('demo_scenarios')
        elif args.action=='plan':
            result=await call('demo_plan_scenario',scenario=args.scenario,expected_revision=args.revision,source_revision=args.from_revision)
        else:
            result=await call('demo_apply_scenario',**request)
    if not sys.stdout.isatty():sys.stdout.reconfigure(encoding='utf8')
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':asyncio.run(main())
