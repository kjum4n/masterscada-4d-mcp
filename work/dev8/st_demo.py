"""Use the six ST tools over MCP stdio. No direct project access."""
import argparse,asyncio,json
from pathlib import Path
from client import connect

async def main(args):
    async with connect() as (_,call):
        opts={}
        if args.action!='catalog':
            opts['expected_revision']=args.revision or (await call('demo_status'))['revision']
            if args.action!='inspect' or args.file:
                data=json.loads((args.file or Path(__file__).with_name('st_example.json')).read_bytes())
                if args.action in ('plan','apply'):opts['spec']=data['spec']
                else:opts['owner']=data['spec']['owner']
                if args.action=='test':opts['frames']=data['frames']
            if args.action=='apply':
                if not args.revision or not args.plan_id:raise SystemExit('apply requires --revision and --plan-id from plan')
                opts['plan_id']=args.plan_id
        result=await call('demo_st_'+args.action,**opts)
        print(json.dumps(result,indent=2,ensure_ascii=False,allow_nan=False))
        return int(args.action=='test' and not (result['runtime']['passed'] and result['runtime']['stopped']))

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['catalog','plan','apply','inspect','verify','test'])
    parser.add_argument('--file',type=Path,help='JSON with spec and optional frames (default st_example.json)')
    parser.add_argument('--revision')
    parser.add_argument('--plan-id')
    raise SystemExit(asyncio.run(main(parser.parse_args())))
