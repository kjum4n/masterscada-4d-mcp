"""Client-side file checks. No network, installed SDK, project or report assets."""
import sys,os,tempfile,hashlib,base64,json,asyncio,subprocess
from pathlib import Path
from unittest.mock import patch
import save_matrix as s
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import runtime_online as a
import matrix as m
series=[dict(source_ms=i*1000,quality='good',quality_code=0,value=3600.0) for i in range(1,6)]
profile=dict(tags={'Rate':[1,'REAL']})
index=(10000,{'Rate':(dict(state='indexed',first_ms=1000,last_ms=10000,type='REAL'),{})})
def raw(args,meta,typ,start,end,paged):
    assert (start,end)==(1000,5000) and paged
    return series,False
with patch.object(a,'profile',return_value=profile),patch.object(a,'state',return_value='test'),\
     patch.object(a,'observe',side_effect=lambda p,k,q:dict(connection='connected',**q({}))),\
     patch.object(a,'archive_index',return_value=index),patch.object(a,'raw_points',side_effect=raw):
    meta=a.archive_totals(['Rate'],4,2000,['Rate'],5000)['tags']['Rate']
    rows=a.period_preview(['Rate'],4,1000,2000,['Rate'],5000)
    change=a.change_preview([a.ChangeColumn(tag='Rate')],4,0,1000,2,None,5000)
    col=m.Measure(label='Flow',unit='unit',op='flow',per='hour',method='linear',max_gap_seconds=2)
    machine=m.LiveEquipment(group='Test',name='Meter',tags=['Rate'])
    channel=m.live_preview([col],[machine],4,1,end_ms=5000)['rows'][0]['channels'][0]
    key='integral_per_hour_input'
    assert meta[key]==rows['tags']['Rate']['totals'][key]==channel['total']['value']==4
    assert sum(x['cells']['Rate'][key] for x in rows['rows'])==4
    for record in [rows['tags']['Rate'],change['columns']['Rate'],channel]:
        assert record['samples_sha256']==meta['samples_sha256']
    for update in [dict(quality_code=32),dict(value=0),dict(source_ms=3001)]:
        replaced=[*series[:2],dict(series[2],**update),*series[3:]]
        assert a.sample_evidence(replaced)['samples_sha256']!=meta['samples_sha256']
    try:a.change_preview([a.ChangeColumn(tag='Rate')],4,0,1000,2,change['next_cursor'],4999)
    except a.ToolError:pass
    else:raise AssertionError('changed interval')
def payload(raw):
    return dict(size=len(raw),base64=base64.b64encode(raw).decode(),sha256=hashlib.sha256(raw).hexdigest())
data=dict(xlsx=b'PK\x03\x04stub',pdf=b'%PDF-stub')
files={k:payload(v) for k,v in data.items()}
result=dict(connection='connected',rows=[dict(channels=[channel])],files=files,start_ms=1000,end_ms=2000,overall=dict(partial=True))
def reject(fn):
    try:fn()
    except ValueError:return
    raise AssertionError('invalid input accepted')
for name in ['','../a','a/b','a:b',' a','%TEMP%','a'*57]:reject(lambda:s.local_name(name))
for raw in [b'{}',b'[]',b'{"equipment":[],"measures":[],"output":"data"}',b'{"measures":[],"equipment":[],"equipment":[]}']:
    reject(lambda:s.options(raw))
for item in [dict(files['pdf'],size=0),dict(files['pdf'],sha256='0'*64),dict(files['pdf'],base64='??'),files['xlsx']]:
    reject(lambda:s.unpack(dict(result,files=dict(files,pdf=item))))
reject(lambda:s.unpack(dict(result,connection='disconnected')))
reject(lambda:s.unpack(dict(result,files={'pdf':files['pdf']})))
async def check():
    requests=[]
    async def call(name,**params):
        requests.append((name,params))
        return result
    req=s.options(b'{"measures":[],"equipment":[]}')
    folder,receipt=await s.export(call,req,'demo')
    assert requests==[('runtime_matrix_preview',dict(req,output='both'))]
    assert receipt['sources'][0]['samples_sha256']==meta['samples_sha256']
    assert receipt['partial'] and receipt['repeat']==dict(req,end_ms=2000)
    assert json.loads((folder/'receipt.json').read_bytes())==receipt
    for key,val in data.items():assert (folder/('matrix.'+key)).read_bytes()==val
    try:await s.export(call,req,'demo')
    except ValueError:pass
    else:raise AssertionError('existing folder')
    assert len(requests)==1
    try:await s.export(call,dict(req,end_ms=2100),'changed')
    except ValueError:pass
    else:raise AssertionError('wrong end')
    with patch.object(Path,'write_text',side_effect=OSError):
        try:await s.export(call,req,'failure')
        except OSError:pass
        else:raise AssertionError('incomplete receipt')
    assert list(Path.cwd().iterdir())==[folder]
    run=subprocess.run([sys.executable,'-B',s.__file__,'demo'],input=json.dumps(req).encode(),capture_output=True,timeout=30)
    assert run.returncode and b'output already exists' in run.stderr,run.stderr[-200:]
if __name__=='__main__':
    os.environ.pop('MS4D_TRUSTED_TEST_HOST',None)
    os.environ.pop('MS4D_DIAGNOSTIC_PROFILE',None)
    base=Path.cwd()
    with tempfile.TemporaryDirectory() as temp:
        try:
            os.chdir(temp)
            asyncio.run(check())
        finally:os.chdir(base)
    print('PASS client export, pinned receipt, CLI, stale data, failed write, no overwrite or partial results')
