"""No .NET or Firebird execution. Tiny temporary fixtures only."""
from synthetic import write_test_info
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
import sys,subprocess,shutil,tempfile,json,os
here=Path(__file__).resolve().parent
sys.path.insert(0,str(here.parents[1]))
from outputs import demo_doctor as doctor,demo_store as store


def check(report,name,status):
    hits=[c for c in report['checks'] if c['code']==name]
    assert len(hits)==1 and hits[0]['status']==status,(name,report)
    return hits[0]['details']


def invoke(root,*flags,code,isolated=False):
    script=root/'work'/'dev8'/'doctor.py'
    command=[sys.executable,'-B']+(['-S'] if isolated else [])+[str(script),'--json',*flags]
    p=subprocess.run(command,cwd=root,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                     creationflags=subprocess.CREATE_NO_WINDOW,timeout=60,
                     env={**os.environ,'PYTHONIOENCODING':'utf8','PYTHONPATH':''})
    assert p.returncode==code,(code,p.returncode,p.stderr[:200],p.stdout[:500])
    result=json.loads(p.stdout)
    assert result['status']=='error' and result['counts']['error']>=1
    return result


def test(root):
    package=root/'work'/'dev8'
    modules=root/'outputs'
    lab=package/'lab'
    package.mkdir(parents=True)
    modules.mkdir()
    shutil.copyfile(here/'doctor.py',package/'doctor.py')
    check(invoke(root,code=2,isolated=True),'BOOTSTRAP_INCOMPLETE','error')
    for name in doctor.MODULES:
        shutil.copyfile(here.parents[1]/'outputs'/(name+'.py'),modules/(name+'.py'))
    for name in doctor.HELPERS:
        (package/name).parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(here/name,package/name)
    for filename,_,_ in doctor.SPECS.values():shutil.copyfile(here/filename,package/filename)
    report=invoke(root,code=2,isolated=True)
    assert set(check(report,'DEPENDENCIES','error')['missing'])==set(doctor.PACKAGES)
    check(report,'STORE_IMPORT','error')
    check(report,'SCENARIOS','ok')
    check(report,'LAB','error')
    check(report,'HISTORY','skipped')
    assert not lab.exists()
    print('PASS: stdlib-only CLI without site packages and missing bootstrap')
    report=invoke(root,'--overview',code=2)
    check(report,'STDIO','ok')
    check(report,'OVERVIEW','skipped')
    check(report,'LAB','error')
    assert not lab.exists() and report['snapshot'] is None
    config=subprocess.run([sys.executable,'-B',str(package/'doctor.py'),'--config-example'],
                          cwd=root,capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW,
                          timeout=60,env={**os.environ,'PYTHONIOENCODING':'utf8','PYTHONPATH':''})
    assert config.returncode==2 and not config.stdout and b'LAB' in config.stderr
    assert not lab.exists()
    print('PASS: stdio works without a lab, inventory skipped, no auto-install or TOML on failure')
    with (package/'reserve.json').open('ab') as f:f.write(b' ')
    (modules/'demo_graph.py').write_text('bad syntax !',encoding='ascii')
    with patch.object(doctor.shutil,'disk_usage',return_value=SimpleNamespace(free=1024)):
        report=doctor.inspect_package(root=root)
    assert check(report,'SCENARIOS','error')['invalid']==['reserve']
    assert check(report,'PACKAGE_FILES','error')['invalid']==['outputs/demo_graph.py']
    check(report,'FREE_SPACE','error')
    check(invoke(root,'--stdio',code=3),'STDIO','error')
    print('PASS: modified recipe, invalid source, failed handshake and low space')
    (lab/'bin'/'fb_x64').mkdir(parents=True)
    (lab/'bin'/'Probe.dll').write_bytes(b'not a PE image')
    (lab/'bin'/'fb_x64'/'fbembed.dll').write_bytes(b'bad library')
    with patch.object(store,'lab',lab):
        report=doctor.inspect_package(store,root=root)
        for key in ['PROBE','FIREBIRD','COMPONENTS','LAYOUT']:check(report,key,'error')
        check(report,'HISTORY','skipped')
        baseline=lab/'baseline'
        (lab/'jobs').mkdir()
        (baseline/'Queries').mkdir(parents=True)
        write_test_info(baseline/'info.xml')
        db=baseline/'Examples.fdb'
        db.write_bytes(b'fixture')
        store.write_new(lab/'baseline.sha256',store.digest(baseline))
        store.write_new(lab/'current.txt','baseline')
        assert not (lab/'editor.lock').exists()
        result=doctor.inspect_package(store,root=root)
        assert check(result,'HISTORY','ok')['verified_snapshots']==1
        with patch.object(store,'MAX_REVISIONS',1):
            full=doctor.inspect_package(store,deep=True,root=root)
            assert check(full,'HISTORY','warning')['remaining_revisions']==0
            assert full['snapshot']['revision_limit']==1 and full['snapshot']['verified_snapshots']==1
        print('PASS: full synthetic history remains readable and reports a capacity warning')
        assert not (lab/'editor.lock').exists()
        with store.editor_lock():
            base=store.checked('baseline')[1]
            with store.stage_from(baseline,base['sha256']) as stage:
                (stage/'Examples'/'Examples.fdb').write_bytes(b'synthetic')
                record=store.publish(stage,base,'apply')
        db.write_bytes(b'corrupt old copy')
        fast=doctor.inspect_package(store,root=root)
        assert check(fast,'HISTORY','ok')['verified_snapshots']==1
        check(doctor.inspect_package(store,deep=True,root=root),'HISTORY','error')
        db.write_bytes(b'fixture')
        assert check(doctor.inspect_package(store,deep=True,root=root),'HISTORY','ok')['verified_snapshots']==2
        (stage/'Examples'/'Examples.fdb').write_bytes(b'corrupt active copy')
        check(doctor.inspect_package(store,root=root),'HISTORY','error')
        (stage/'Examples'/'Examples.fdb').write_bytes(b'synthetic')
        (stage/'revision.json').write_text(json.dumps(dict(record,parent=stage.name)),encoding='utf8')
        check(doctor.inspect_package(store,root=root),'HISTORY','error')
        assert store.pointer()==stage.name
    print('PASS: missing and damaged components, no lock creation, current vs deep hashes, cyclic history')


if __name__=='__main__':
    with tempfile.TemporaryDirectory(dir=here) as tmp:test(Path(tmp))
    print('PASS')
