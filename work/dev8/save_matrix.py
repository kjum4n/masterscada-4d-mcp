"""Save a single read-only runtime_matrix_preview response on a Windows client."""
from pathlib import Path
import argparse,asyncio,base64,hashlib,json,os,re,sys,tempfile
from client import connect

def valid(ok,why):
    if not ok:raise ValueError(why)

def local_name(value):
    valid(isinstance(value,str) and re.fullmatch('[A-Za-z0-9_-]{1,56}',value),'use a short local name')
    return 'matrix-'+value

def options(raw):
    def pairs(items):
        valid(len(items)==len(dict(items)),'duplicate setting')
        return dict(items)
    valid(0<len(raw)<=65536,'provide a JSON request up to 64 KiB')
    data=json.loads(raw.decode('utf-8-sig'),object_pairs_hook=pairs)
    valid(type(data)==dict and data.pop('output','both')=='both','expected a request for both files')
    valid({'measures','equipment'}<=data.keys()<=
          {'measures','equipment','seconds','interval_seconds','end_ms'},'unexpected request fields')
    if 'end_ms' in data:valid(type(data['end_ms'])==int,'end_ms must be an integer')
    return data

def unpack(result):
    valid(result.get('connection')=='connected','no connected snapshot')
    files=result.get('files')
    valid(type(files)==dict and set(files)=={'xlsx','pdf'},'expected two files')
    decoded={}
    for name,signature in [('xlsx',b'PK\x03\x04'),('pdf',b'%PDF-')]:
        item=files[name]
        valid(type(item)==dict and type(item.get('base64'))==str and len(item['base64'])<=700000,'invalid payload')
        raw=base64.b64decode(item['base64'],validate=True)
        valid(raw.startswith(signature) and len(raw)==item.get('size') and
              hashlib.sha256(raw).hexdigest()==item.get('sha256'),'incorrect file or digest')
        decoded[name]=raw
    valid(sum(map(len,decoded.values()))<=524288,'report too large')
    return decoded

async def export(call,request,name):
    root=Path.cwd()
    valid(os.name=='nt' and re.fullmatch('[A-Za-z]:',root.drive),'use a local Windows folder')
    import ctypes
    valid(ctypes.windll.kernel32.GetDriveTypeW(root.anchor) in (2,3) and root.resolve()==root,
          'use a local folder without redirected paths')
    target=root/local_name(name)
    valid(not os.path.lexists(target),'output already exists')
    result=await call('runtime_matrix_preview',**request,output='both')
    files=unpack(result)
    end=result['end_ms']
    valid(type(end)==int and request.get('end_ms',end)==end,'unexpected snapshot time')
    receipt=dict(start_ms=result['start_ms'],end_ms=end,partial=result['overall']['partial'],
                 repeat=dict(request,end_ms=end),files={})
    receipt['sources']=[{key:channel[key] for key in ('alias','index_state','records','first_sample_ms',
                       'last_sample_ms','samples_sha256','warnings')} for row in result['rows'] for channel in row['channels']]
    with tempfile.TemporaryDirectory(dir=root) as folder:
        stage=Path(folder)/'report'
        stage.mkdir()
        for ext,raw in files.items():
            path=stage/('matrix.'+ext)
            with path.open('xb') as f:f.write(raw)
            valid(path.read_bytes()==raw,'saved file mismatch')
            receipt['files'][path.name]=dict(size=len(raw),sha256=hashlib.sha256(raw).hexdigest())
        (stage/'receipt.json').write_text(json.dumps(receipt,indent=2,ensure_ascii=False,allow_nan=False),encoding='utf8')
        # Same-volume Windows rename refuses an existing destination.
        stage.rename(target)
    return target,receipt

async def main(name):
    request=options(sys.stdin.buffer.read(65537))
    async with connect(profile='runtime') as (_,call):
        target,receipt=await export(call,request,name)
    print(json.dumps(dict(folder=target.name,end_ms=receipt['end_ms'],partial=receipt['partial'])))

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    parser.add_argument('name',help='Output folder suffix. Supply UTF-8 report arguments on stdin.')
    try:asyncio.run(main(parser.parse_args().name))
    except Exception as exc:
        while isinstance(exc,BaseExceptionGroup) and exc.exceptions:exc=exc.exceptions[0]
        raise SystemExit(str(exc)[:240]) from None
