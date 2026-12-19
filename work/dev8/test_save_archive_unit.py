import asyncio,json,csv,hashlib,tempfile,os
from pathlib import Path
import save_archive as s
def sample(t,value,code=0):
    return dict(source_ms=t,value=value,quality_code=code,quality='unknown' if code is None else 'good' if code==0 else 'nonzero')
def shape(rows,lo,offset,total,token,finished):
    points=rows[offset:offset+1]
    return dict(connection='connected',index_state='indexed',project_id='demo',project_version='one',
                tag='Raw',type='INT',slice_start_ms=lo,slice_stop_ms=lo+1000,slice_records=len(rows),
                slice_sha256=s.digest(rows),slice_offset=offset,samples=points,slice_complete=offset+len(points)==len(rows),
                records_read=total,next_cursor=token,complete=finished)
async def run():
    data=[sample(1010,0),sample(1010,None,None)]
    def pages():
        return [shape(data,1000,0,1,'a',False),shape(data,1000,1,2,'b',False),
                shape([],2000,0,2,'c',False),shape([sample(3200,-8,12)],3000,0,3,None,True)]
    async def invoke(name,results):
        async def call(tool,**args):
            assert tool=='runtime_archive_range' and args['tag']=='Raw'
            return results.pop(0)
        return await s.export(call,name,'Raw',1000,4000,1000,1)
    target,receipt=await invoke('Run1',pages())
    assert receipt['records']==3 and receipt['null_or_non_good']==2 and receipt['empty_slices']==1
    raw=(target/'samples.csv').read_bytes()
    assert receipt==json.loads((target/'receipt.json').read_bytes())
    assert receipt['sha256']==hashlib.sha256(raw).hexdigest()
    rows=list(csv.DictReader(raw.decode('utf-8-sig').splitlines(),delimiter=';'))
    assert [r['value'] for r in rows]==['0','','-8']
    for name,fields in [('Run1',{}),('../folder',{}),('Drift',dict(slice_sha256='bad')),
                        ('Stopped',dict(connection='disconnected')),('Bad',dict(project_version='two')),
                        ('Offset',dict(slice_offset=8)),('Lost',dict(next_cursor=None)),('Early',dict(complete=True))]:
        frames=pages()
        frames[1].update(fields)
        try:await invoke(name,frames)
        except ValueError:pass
        else:raise AssertionError(name)
        assert list(Path.cwd().iterdir())==[target] and (target/'samples.csv').read_bytes()==raw
    try:s.csv_row(sample(1001,'=SUM(A1)'))
    except ValueError:pass
    else:raise AssertionError('invalid sample')
here=Path.cwd()
with tempfile.TemporaryDirectory(dir=here) as root:
    os.chdir(root)
    try:asyncio.run(run())
    finally:os.chdir(here)
print('PASS archive CSV, digest, null, negative, interruption, tampering, no overwrite or partial files')
