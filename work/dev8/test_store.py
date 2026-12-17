"""Fault injection in a separate temporary synthetic store. No database engine needed."""
from synthetic import write_test_info
import sys,tempfile,shutil
from pathlib import Path
from unittest.mock import patch
from contextlib import contextmanager
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from outputs import demo_store as s


@contextmanager
def rejects(message):
    try:
        yield
    except s.ToolError as e:
        assert message in str(e),e
    else:raise AssertionError('Expected '+message)


def main():
    original=s.lab
    with tempfile.TemporaryDirectory(dir=original.parent) as tmp,patch.object(s,'lab',Path(tmp)) as mock:
        lab=s.lab
        (lab/'jobs').mkdir()
        folder=lab/'baseline'
        (folder/'Queries').mkdir(parents=True)
        write_test_info(folder/'info.xml')
        (folder/'Examples.fdb').write_bytes(b'synthetic')
        s.write_new(lab/'baseline.sha256',s.digest(folder))
        s.write_new(lab/'current.txt','baseline')
        with s.editor_lock():
            rev,src,base=s.require_current('baseline')
            try:
                with s.stage_from(src,base['sha256']) as stage:
                    (stage/'Examples'/'Examples.fdb').write_bytes(b'changed')
                    with patch.object(s.os,'replace',side_effect=PermissionError('simulated denial')):
                        s.publish(stage,base,'apply')
            except PermissionError as exc:
                assert 'simulated denial' in str(exc)
            else:raise AssertionError('Expected failure before pointer replacement')
            assert not list((lab/'jobs').iterdir()) and s.require_current(rev)[-1]==base
            with s.stage_from(src,base['sha256']) as stage:
                (stage/'Examples'/'Examples.fdb').write_bytes(b'changed')
                s.publish(stage,base,'apply')
            new=stage.name
            assert s.require_current(new)[-1]['parent']==rev
            with rejects('Invalid revision'):s.folder_for('../baseline')
            original_file=src/'Examples.fdb'
            original_file.write_bytes(b'mismatch')
            with rejects('integrity'):s.checked('baseline')
        with rejects('integrity'):s.rollback(new,False)
        assert s.pointer()==new
        original_file.write_bytes(b'synthetic')
        result=s.rollback(new,False)
        assert s.checked(result['revision'])[-1]['sha256']==base['sha256']
        revert=s.rollback(result['revision'],False)
        assert s.checked(revert['revision'])[-1]['sha256']==s.checked(new)[-1]['sha256']
        (src/'Queries'/'unexpected').touch()
        with rejects('Unexpected project files'):s.folder_for('baseline')
        print('PASS: pointer failure, cleanup, parent integrity failure, undo of rollback, unexpected files')


if __name__=='__main__':main()
