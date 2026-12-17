"""Small fixed, versioned scenarios. The client cannot supply filenames or steps."""
from hashlib import sha256
import json
import re
from typing import Literal
from mcp.server.mcpserver.exceptions import ToolError

ScenarioName=Literal['station','reserve']
if __package__:
    from .demo_package import SPECS
else:
    from demo_package import SPECS


def read_spec(directory,name):
    if name not in SPECS:
        raise ToolError('Unknown built-in scenario')
    filename,expected,title=SPECS[name]
    path=directory/filename
    if (not path.is_absolute() or path.resolve()!=path or not path.is_file() or
        path.stat().st_nlink!=1 or path.stat().st_size>128*1024):
        raise ToolError('Expected an independent built-in scenario file')
    payload=path.read_bytes()
    if sha256(payload).hexdigest()!=expected:
        raise ToolError('Built-in scenario integrity check failed. Restore the matching package file.')
    steps=json.loads(payload.decode('utf-8-sig'))['steps']
    window=next(step for step in steps if step['op']=='screen')
    effects=[]
    for step in steps:
        if step['op']=='startup':
            effects.append(dict(op='startup',path=step['parent']+[step['name']],
                                description='Назначить стартовое окно АРМ 1'))
        if step['op']=='isolate_example':
            effects.append(dict(op='isolate_example',path=['Объект 1'],
                                description='Отключить исполнение штатного объекта в копии Examples'))
    meta=dict(scenario=name,title=title,scenario_sha256=expected,steps=len(steps),
              screen=window['parent']+[window['name']],width=window['width'],height=window['height'],
              instances=[dict(path=s['parent']+[s['name']],template=s['template']) for s in steps if s['op']=='instance'],
              elements=len(window['elements']),bindings=sum(len(s.get('bindings',[])) for s in steps),
              commands=sum(len(s.get('commands',[])) for s in steps),effects=effects)
    return meta,steps


def check_args(revision,plan_id,expected_content_id):
    if not re.fullmatch('baseline|[0-9a-f]{32}',revision):
        raise ToolError('Expected an exact demo revision')
    if not all(re.fullmatch('[0-9a-f]{64}',value) for value in (plan_id,expected_content_id)):
        raise ToolError('Use the plan_id and expected_content_id from demo_plan_scenario')


def compact(meta,plan):
    rows=[]
    for step in plan:
        row={k:step[k] for k in ('step','op','path','action')}
        if step.get('added'):row['added_count']=len(step['added'])
        if step.get('parameters'):row['parameters']=step['parameters']
        if step.get('template'):row['template']=step['template']
        rows.append(row)
    effects=[dict(effect,will_change=any(row['op']==effect['op'] and row['action']!='unchanged' for row in rows))
             for effect in meta['effects']]
    return dict(**{k:v for k,v in meta.items() if k!='effects'},effects=effects,plan=rows)


def preview(meta,result):
    compact_plan=compact(meta,result['plan'])
    lint=result['lint']
    summary=lint['summary']
    allowed=not summary['errors'] and not result['historical']
    args=dict(scenario=meta['scenario'],expected_revision=result['revision'],
              plan_id=result['plan_id'],expected_content_id=result['content_id'])
    return dict(**compact_plan,project='demo',status='preview',revision=result['revision'],
                current=result['current'],historical=result['historical'],can_apply=allowed,
                verified=result['verified'],changed_steps=result['changed_steps'],
                plan_id=result['plan_id'],content_id=result['content_id'],
                diff_summary=result['diff']['summary'],lint_policy='errors',lint_summary=summary,
                lint_sample=lint['sample'][:5],lint_truncated=summary['total']>5,
                apply_arguments=args if allowed else None)


def applied(meta,result):
    return dict(project='demo',scenario=meta['scenario'],scenario_sha256=meta['scenario_sha256'],
                **{k:result[k] for k in ('status','previous','revision','changed_steps','plan_id','content_id',
                                          'lint_policy','lint_summary')})

def check_pair(plan_id,content_id):
    if plan_id is None and content_id is None:return
    if not all(isinstance(v,str) and re.fullmatch('[0-9a-f]{64}',v) for v in (plan_id,content_id)):
        raise ToolError('Provide both plan_id and expected_content_id from demo_plan_scenario')


def measured_window(g,meta):
    """Only the window named in the verified built-in scenario. Never return a partial diagram."""
    root=g.resolve(None,meta['screen'],{'screen'})
    summary,order=g.screen(root,False)
    screen=g.items[root]
    if len(order)>128 or summary['commands']+summary['bindings']>128:
        raise ToolError('Screen preview exceeds 128 elements or 128 flows')
    if any(summary[k]!=meta[k] for k in ('elements','commands','bindings')) or any(
            screen[k]!=meta[k] for k in ('width','height')):
        raise ToolError('Screen does not match the complete built-in scenario')
    window=dict(screen=screen,summary=summary,rows=[g.graphic(n,i) for n,i in order])
    if len(json.dumps(window,ensure_ascii=False,allow_nan=False).encode('utf8'))>196608:
        raise ToolError('Screen preview exceeds 192 KiB')
    return window


def inspection(meta,result):
    """A static proof, never an application request. Numeric IDs belong to this preview only."""
    plan=preview(meta,result)
    return dict(schema_version=1,project='demo',status='screen_preview',
                source_revision=result['revision'],source_sha256=result['source_sha256'],
                source_version=result['source_version'],candidate_version=result['candidate_version'],
                window=result['window'],**{k:plan[k] for k in (
                    'scenario','scenario_sha256','current','historical','verified','changed_steps',
                    'plan','effects','content_id','diff_summary','lint_summary','lint_sample','lint_truncated')})
