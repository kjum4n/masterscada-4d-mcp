"""Register one user-prepared trusted lab/native/inbox/<project> copy. No paths via MCP."""
import sys,os,fdb
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import native_program as n
from demo_package import FIREBIRD_SHA256

def index(job):
    fb=n.store.local(n.store.lab/'bin/fb_x64',directory=True)
    dll=n.store.local(fb/'fbembed.dll')
    n.check(n.store.sha(dll)==FIREBIRD_SHA256,'unexpected embedded driver')
    path=next(n.directory(job).glob('*.fdb'))
    with os.add_dll_directory(str(fb)):
        fdb.load_api(str(dll))
        db=fdb.connect(database=str(path).encode('mbcs'),user='SYSDBA',charset='UTF8')
        try:
            db.begin(tpb=fdb.ISOLATION_LEVEL_READ_COMMITED_RO)
            def q(sql,*args):return db.cursor().execute(sql,args).fetchall()
            n.check(q('select mon$read_only from mon$transactions where mon$transaction_id=current_transaction')==[(1,)],'read-only required')
            types=dict(q('select name,typeid from types'))
            rows=[]
            for lang,end in [('FBD','FBD'),('LAD','LD')]:
                kind=types.get('MasterSCADA.Program.Program'+end)
                if kind is None:continue
                for i, in q('select itemid from items where typeid=?',kind):
                    label=q('select "VALUE" from propsstr where itemid=? and typeid=?',i,types['DisplayName'])
                    owner=q('select sourceid from links where typeid=? and targetid=?',types['Own'],i)
                    rows.append(dict(id=i,name=label[0][0] if label else '',language=lang,group_id=owner[0][0] if owner else None))
            kind=types.get('MasterSCADA.Program.ProgramST')
            if kind is not None:
                for i,label,owner in q('select a.itemid,b."VALUE",l.sourceid from items a left join propsstr b on b.itemid=a.itemid and b.typeid=? left join links l on l.targetid=a.itemid and l.typeid=? where a.typeid=?',types['DisplayName'],types['Own'],kind):
                    rows.append(dict(id=i,name=label or '',language='ST',group_id=owner))
            return sorted(rows,key=lambda r:r['id'])
        finally:db.close()

if __name__=='__main__':
    with n.store.editor_lock():
        inbox=n.store.local(n.root/'inbox',directory=True)
        src,=inbox.iterdir()
        n.check(not (n.root/'active.json').exists(),'already staged')
        original=n.manifest(src)
        with n.scratch(src,original) as job:
            rows=index(job)
            # Embedded Firebird may update the database header on attach even
            # when all SQL is read-only. Restore the exact unopened bytes.
            folder=n.directory(job)
            db=next(folder.glob('*.fdb'))
            n.shutil.copyfile(n.store.local(src/db.name),n.store.local(db))
            n.check(n.manifest(folder)==original,'inbox changed while indexing')
            n.publish(job,rows)
            print(job,len(rows))
