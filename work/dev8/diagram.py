"""Exercise LAD and FBD tools via MCP stdio using a local JSON spec and frames."""
import argparse,asyncio,json
from pathlib import Path
from client import connect

async def main(a):
    async with connect() as (_,call):
        action=a.action
        tool='demo_diagram_'+action
        args={}
        if action not in ('catalog','preview'):
            args['expected_revision']=a.revision or (await call('demo_status'))['revision']
        if a.file:
            data=json.loads(a.file.read_bytes())
            spec=data.get('spec',{})
            if action=='blocks':
                tool='demo_block_list'
                args['owner']=data.get('owner') or spec['owner']
            elif action in ('patch-plan','patch-apply'):
                tool='demo_block_'+action.replace('-','_')
                args.update(owner=data['owner'],edits=data['edits'])
                if action=='patch-apply':
                    if not (a.revision and a.plan_id):raise SystemExit('Use --revision and --plan-id from patch-plan')
                    args['plan_id']=a.plan_id
            elif action=='test' and 'edits' in data:
                args['owner']=data['owner']
                preview=await call('demo_block_patch_plan',edits=data['edits'],**args)
                if preview['operation']!='unchanged':raise SystemExit('Patch not applied')
                args['frames']=data['frames']
            elif action=='preview':args['spec']=spec
            elif action in ('apply','plan'):
                args['spec']=spec
                if action=='plan':
                    if spec['language'] not in ('LAD','FBD'):raise SystemExit('Choose LAD or FBD')
                    tool='demo_'+spec['language'].lower()+'_plan'
                else:
                    if not (a.revision and a.plan_id):raise SystemExit('Use --revision and --plan-id from plan')
                    args['plan_id']=a.plan_id
            elif action in ('inspect','verify','test'):
                args['owner']=spec['owner']
                if action=='test':
                    current=await call('demo_diagram_inspect',**args)
                    preview=await call('demo_fbd_plan' if spec['language']=='FBD' else 'demo_lad_plan',
                                       spec=spec,expected_revision=args['expected_revision'])
                    if preview['content_id']!=current['content_id']:raise SystemExit('File differs from committed diagram')
                    args['frames']=data['frames']
        elif action not in ('inspect','catalog'):
            raise SystemExit('--file is required for this action')
        result=await call(tool,**args)
        if action=='preview':
            print(result['svg'])
            return 0
        print(json.dumps(result,indent=2,ensure_ascii=True,allow_nan=False))
        if action=='test' and not (result['runtime']['passed'] and result['runtime']['stopped']):return 1
        return 0

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['blocks','patch-plan','patch-apply','catalog','preview','plan','apply','inspect','verify','test'])
    p.add_argument('--file',type=Path)
    p.add_argument('--revision')
    p.add_argument('--plan-id')
    raise SystemExit(asyncio.run(main(p.parse_args())))
