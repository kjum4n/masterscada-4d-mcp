"""Synthetic preview boundaries and CLI guards. No editor, database or runtime."""
from types import SimpleNamespace
import json
from test_store import rejects
from outputs import demo_scenarios as presets
from screen_demo import from_plan,preview_header,explain


def invalid(fn):
    try:fn()
    except ValueError:return
    raise AssertionError('Expected rejection')


def test():
    presets.check_pair(None,None)
    presets.check_pair('a'*64,'b'*64)
    for pair in [(None,'a'*64),('a'*64,None),('x'*64,'a'*64),('a'*64,'b'*65)]:
        with rejects('Provide both'):presets.check_pair(*pair)
    print('PASS: paired checksums required if provided')
    meta=dict(screen=['x'],width=100,height=80,elements=1,commands=0,bindings=0)
    summary=dict(elements=1,commands=0,bindings=0,connected=0)
    g=SimpleNamespace(items={2:dict(path=['x'],width=100,height=80)},resolve=lambda *a:2,
                      screen=lambda *a:(summary,[(1,3)]),graphic=lambda *a:dict(text='ok'))
    assert presets.measured_window(g,meta)['rows']==[{'text':'ok'}]
    for wrong in [dict(meta,width=99),dict(meta,commands=1),dict(meta,elements=2)]:
        with rejects('complete built-in'):presets.measured_window(g,wrong)
    g.graphic=lambda *a:dict(text='Ж'*100000)
    with rejects('192 KiB'):presets.measured_window(g,meta)
    g.screen=lambda *a:(summary,[(1,3)]*129)
    with rejects('128 elements'):presets.measured_window(g,meta)
    g.screen=lambda *a:(dict(summary,bindings=129),[])
    with rejects('128 flows'):presets.measured_window(g,meta)
    print('PASS: wrong geometry, partial topology, oversized window and excessive connections rejected')
    plan=dict(project='demo',status='preview',verified=True,scenario='station',revision='baseline',
              current='a'*32,historical=True,plan_id='b'*64,content_id='c'*64,diff_summary=dict(content_id='c'*64))
    def request(p):return from_plan('station',json.dumps(p).encode())
    assert request(plan)==dict(scenario='station',source_revision='baseline',expected_revision='a'*32,
                              plan_id='b'*64,expected_content_id='c'*64)
    for change in [dict(scenario='reserve'),dict(verified=False),dict(project='other'),dict(status='screen_preview'),
                   dict(current='../x'),dict(historical=False),dict(plan_id=None),dict(content_id='0'*64)]:
        invalid(lambda:request(dict(plan,**change)))
    invalid(lambda:from_plan('station',b' '*131073))
    assert 'ревизия' in explain(ExceptionGroup('x',[ValueError('Stale revision')]))
    print('PASS: historical and malformed plan guards, nested CLI diagnostics')
    data=dict(plan,schema_version=1,source_revision='baseline',source_sha256='d'*64,
              source_version='200',candidate_version='210',plan=[dict(op='object',path=['<x>'],action='create')],
              changed_steps=1,effects=[dict(will_change=True,description='<script>')],lint_summary=dict(errors=1,warnings=2),
              lint_sample=[dict(message='<bad>')],lint_truncated=True,diff_summary=dict(content_id='c'*64,total=3))
    text=preview_header(data)
    assert 'заблокировано' in text and '&lt;x&gt;' in text and '&lt;script&gt;' in text and '&lt;bad&gt;' in text
    for wrong in [dict(data,verified=False),dict(data,source_sha256='a'),dict(data,changed_steps=0),
                  dict(data,content_id='d'*64),dict(data,source_revision='..')]:
        invalid(lambda:preview_header(wrong))
    print('PASS: escaped plan, errors and truncated findings, source and result hash labels')


if __name__=='__main__':test()
