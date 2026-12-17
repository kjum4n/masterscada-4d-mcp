"""Use synthetic copies only. No hardware, Firebird or editor is involved."""
import copy,shutil,tempfile,sys
from pathlib import Path
from scenario_demo import arguments_from_preview
from client import here
from test_store import rejects
from outputs import demo_scenarios as presets


def test():
    with tempfile.TemporaryDirectory(dir=here) as tmp:
        folder=Path(tmp)
        with rejects('Unknown built-in'):presets.read_spec(folder,'../example.json')
        with rejects('independent'):presets.read_spec(folder,'station')
        for name,(filename,checksum,_) in presets.SPECS.items():
            file=folder/filename
            shutil.copyfile(here/filename,file)
            meta,steps=presets.read_spec(folder,name)
            assert meta['steps']==len(steps) and meta['scenario_sha256']==checksum
            with file.open('ab') as f:f.write(b' ')
            with rejects('integrity'):presets.read_spec(folder,name)
            file.write_bytes(b'0'*131073)
            with rejects('independent'):presets.read_spec(folder,name)
    print('PASS: unknown scenario, missing file, modified bytes and oversized recipe')
    meta,_=presets.read_spec(here,'station')
    raw=dict(revision='baseline',current='baseline',historical=False,verified=True,changed_steps=2,
             plan_id='a'*64,content_id='b'*64,
             plan=[dict(op='startup',step=1,path=['A'],action='create'),dict(op='isolate_example',step=2,path=['B'],action='disable_execution')],
             diff=dict(summary=dict(total=2)),lint=dict(summary=dict(errors=0,total=0),sample=[]))
    plan=presets.preview(meta,raw)
    assert plan['can_apply'] and all(s['will_change'] for s in plan['effects'])
    args=arguments_from_preview('station',plan)
    presets.check_args(args['expected_revision'],args['plan_id'],args['expected_content_id'])
    for bad in [dict(plan,scenario='reserve'),dict(plan,status='saved_and_reopened'),dict(plan,historical=True),
                dict(plan,apply_arguments=dict(args,steps=[])),dict(plan,verified=False),dict(plan,revision='bad'),
                dict(plan,lint_summary=dict(errors=1))]:
        try:arguments_from_preview('station',bad)
        except ValueError:pass
        else:raise AssertionError('Invalid preview accepted')
    invalid=copy.deepcopy(raw)
    invalid['lint']['summary'].update(errors=1,total=1)
    blocked=presets.preview(meta,invalid)
    assert not blocked['can_apply'] and blocked['apply_arguments'] is None
    with rejects('exact demo revision'):presets.check_args('..','a'*64,'b'*64)
    with rejects('expected_content_id'):presets.check_args('baseline','a'*64,'b'*63)
    print('PASS: explicit effects, invalid previews, mismatched scenario and HMI error guard')


if __name__=='__main__':test()
