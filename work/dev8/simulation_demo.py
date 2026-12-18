"""Drive the simulation tools over stdio. Planning and verification never launch Runtime."""
import argparse,asyncio,json
from client import connect

async def main(args):
    async with connect() as (_,call):
        current=await call('demo_status')
        opts={'expected_revision':args.revision or current['revision']}
        if args.action in ('plan','apply'):
            opts.update(pumps=args.pumps,travel=args.travel,feedback=args.feedback)
        if args.action=='apply':
            opts.update(plan_id=args.plan_id)
        report=await call('demo_simulation_'+args.action,**opts)
        print(json.dumps(report,ensure_ascii=False,indent=2))
        return int(report['status']=='failed')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='action',required=True)
    for action in ('plan','apply','verify','test'):
        p=sub.add_parser(action)
        p.add_argument('--revision',required=action=='apply')
        if action in ('plan','apply'):
            p.add_argument('--pumps',type=int,choices=(1,2,3),default=3)
            p.add_argument('--travel',type=int,choices=(10,20,25,50),default=20)
            p.add_argument('--feedback',type=int,choices=range(1,9),default=3)
        if action=='apply':p.add_argument('--plan-id',required=True)
    raise SystemExit(asyncio.run(main(parser.parse_args())))
