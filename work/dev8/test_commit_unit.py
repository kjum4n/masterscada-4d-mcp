"""Crash and corruption checks on byte-sized synthetic copies only."""
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
import json,shutil,tempfile
from test_store import rejects
from synthetic import write_test_info
from outputs import demo_store as s,demo_doctor as doctor


@contextmanager
def fixture():
    original=s.lab
    with tempfile.TemporaryDirectory(dir=original.parent) as tmp,patch.object(s,'lab',Path(tmp)):
        root=s.lab
        (root/'jobs').mkdir()
        baseline=root/'baseline'
        (baseline/'Queries').mkdir(parents=True)
        write_test_info(baseline/'info.xml')
        (baseline/'Examples.fdb').write_bytes(b'initial')
        s.write_new(root/'baseline.sha256',s.digest(baseline))
        s.write_new(root/'current.txt','baseline')
        yield root


def append(value):
    with s.editor_lock():
        _,src,base=s.require_current(None)
        with s.stage_from(src,base['sha256']) as stage:
            (stage/'Examples/Examples.fdb').write_bytes(value)
            return s.publish(stage,base,'apply',verified_hash=s.digest(stage/'Examples'))


def record(rev):return s.lab/'jobs'/rev/'revision.json'


def state():
    return s.pointer(),sorted(f.name for f in (s.lab/'jobs').iterdir())


def malformed():
    with fixture():
        a=append(b'A')
        b=append(b'B')
        c=append(b'C')
        initial=state()
        first=record(a['revision'])
        saved=first.read_bytes()
        cases=[
            (dict(parent=b['revision']), 'Cyclic'),
            (dict(parent='c'*32),'independent lab'),
            (dict(parent_sha256='0'*64),'parent integrity'),
            (dict(version=100),'Malformed'),(dict(action='invalid'),'Malformed'),
            (dict(created_utc='not a date'),'Malformed'),(dict(steps=2,changed_steps=3,operations=['a','b']),'Malformed'),
            (dict(scenario='reserve'),'Malformed'),(dict(plan_id='wrong'),'Malformed'),
            (dict(action='rollback',restored_from='baseline'),'Rollback record')]
        for fields,reason in cases:
            first.write_text(json.dumps(dict(a,**fields)),encoding='utf8')
            with rejects(reason):append(b'D')
            with rejects(reason):s.rollback(c['revision'],False)
            with rejects(reason):s.rollback(c['revision'],True)
            assert state()==initial
            assert s.require_current(None)[-1]==c
        for raw in [b'{"action":"other",'+saved[1:],b'{"ignored":NaN,'+saved[1:],
                    b'not json',b' '* (s.MAX_RECEIPT_BYTES+1)]:
            first.write_bytes(raw)
            with rejects('Malformed'):append(b'D')
            assert state()==initial
        first.write_bytes(saved)
        assert s.timeline()[0]==c['revision']
        print('PASS: cyclic, missing, inconsistent, duplicate, oversized and malformed older receipts block writes and rollback')
        # Ordinary commits scan metadata and the active/staged files, never all historical databases.
        with patch.object(s,'sha',wraps=s.sha) as hashing:
            d=append(b'D')
            assert len(s.timeline()[1])==5
        databases={call.args[0].parent.parent.name for call in hashing.call_args_list if call.args[0].name=='Examples.fdb'}
        assert databases=={c['revision'],d['revision']},databases
        print('PASS: ordinary commit reads active and staged database only')


def faults():
    with fixture() as root:
        a=append(b'A')
        b=append(b'B')
        initial=state()
        real_write=s.write_new
        real_publish=s.publish
        first=record(a['revision'])
        saved=first.read_bytes()
        def tamper(stage,base,action,**kw):
            assert kw['verified_hash']==a['sha256']
            (stage/'Examples/Examples.fdb').write_bytes(b'mutated before publish')
            return real_publish(stage,base,action,**kw)
        with patch.object(s,'publish',side_effect=tamper),rejects('Verified snapshot changed'):
            s.rollback(b['revision'],False)
        assert state()==initial
        source=first.parent/'Examples/Examples.fdb'
        data=source.read_bytes()
        for mode,reason in [('source','integrity'),('file','integrity'),('receipt','Staged revision'),('pointer','pointer'),
                            ('ancestor','History changed')]:
            def inject(path,value):
                real_write(path,value)
                if path.name!='next.txt':return
                if mode=='source':source.write_bytes(b'late source mutation')
                if mode=='file':(path.parent/'Examples/Examples.fdb').write_bytes(b'late change')
                if mode=='pointer':path.write_text('baseline',encoding='ascii')
                if mode=='receipt':
                    f=path.parent/'revision.json'
                    f.write_text(json.dumps(dict(json.loads(f.read_bytes()),unexpected=True)),encoding='utf8')
                if mode=='ancestor':first.write_text(json.dumps(dict(a,unexpected=True)),encoding='utf8')
            with patch.object(s,'write_new',side_effect=inject),rejects(reason):
                s.rollback(b['revision'],False)
            first.write_bytes(saved)
            source.write_bytes(data)
            assert state()==initial
        with patch.object(s.os,'replace',side_effect=PermissionError('injected failure')):
            try:s.rollback(b['revision'],False)
            except PermissionError as exc:assert 'injected failure' in str(exc)
            else:raise AssertionError('Pointer replacement should have failed')
        assert state()==initial and s.require_current(b['revision'])[-1]==b
        print('PASS: modified rollback bytes, late source or data, receipt, pointer and history changes, failed replacement, cleanup')
        info=s.rollback(b['revision'],True)
        assert info['has_capacity'] and info['restore_sha256']==a['sha256'] and info['previous_sha256']==b['sha256']
        with rejects('Restore digest mismatch'):s.rollback(b['revision'],False,'0'*64)
        assert state()==initial
        restored=s.rollback(b['revision'],False,info['restore_sha256'])
        rev=restored['revision']
        stage=record(rev)
        undo=stage.read_bytes()
        rec=json.loads(undo)
        for fields in [dict(restored_from='baseline'),dict(version='123456'),dict(sha256='0'*64)]:
            stage.write_text(json.dumps(dict(rec,**fields)),encoding='utf8')
            with rejects('Rollback record'):s.timeline()
        stage.write_bytes(undo)
        again=s.rollback(rev,False,b['sha256'])
        assert s.checked(again['revision'])[1]['sha256']==b['sha256'] and len(s.timeline()[1])==5
        print('PASS: guarded preview, rollback origin, hash and version, undo of rollback')


def capacity():
    with fixture(),patch.object(s,'MAX_REVISIONS',3):
        a=append(b'A')
        assert s.rollback(a['revision'],True)['has_capacity']
        b=append(b'B')
        before=state()
        snap=doctor.verify_snapshots(s,True)
        assert snap['remaining_revisions']==0 and snap['verified_snapshots']==3
        info=s.rollback(b['revision'],True)
        assert not info['has_capacity'] and info['history_before']==info['revision_limit']==3
        with rejects('History limit reached'):append(b'C')
        with rejects('History limit reached'):s.rollback(b['revision'],False)
        assert state()==before and s.history(10)['total']==3
        with patch.object(s,'MAX_REVISIONS',2),rejects('History exceeds'):s.timeline()
        assert state()==before
    print('PASS: final available slot, read-only full history, preview and guarded refusal beyond capacity')


if __name__=='__main__':
    malformed()
    faults()
    capacity()
