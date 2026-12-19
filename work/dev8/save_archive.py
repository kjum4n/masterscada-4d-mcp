"""Save one closed archive range from the read-only Runtime profile to a new local CSV folder."""
import argparse,asyncio,csv,hashlib,json,math,os,re,tempfile
from datetime import datetime,timezone
from pathlib import Path
from client import connect
from save_matrix import valid,local_name

def digest(rows):
    records=[[r['source_ms'],r['value'],r['quality'],r.get('quality_code')] for r in rows]
    return hashlib.sha256(json.dumps(records,allow_nan=False,separators=(',',':')).encode()).hexdigest()

def csv_row(row):
    t,v,code=row['source_ms'],row['value'],row['quality_code']
    valid(type(t) is int and 0<t<253402300799000,'bad timestamp')
    valid(v is None or type(v) is bool or type(v) in (float,int) and math.isfinite(v),'bad sample')
    valid(code is None or type(code) is int and 0<=code<=4294967295,'bad status')
    status='unknown' if code is None else 'good' if code==0 else 'nonzero'
    valid(row['quality']==status,'inconsistent quality')
    utc=datetime.fromtimestamp(t/1000,timezone.utc).isoformat(timespec='milliseconds')
    return (t,utc,v,status,code)

async def export(call,name,tag,start_ms,stop_ms,slice_ms=300000,limit=500):
    import ctypes
    root=Path.cwd()
    valid(os.name=='nt' and re.fullmatch('[A-Za-z]:',root.drive) and root.resolve()==root and
          ctypes.windll.kernel32.GetDriveTypeW(root.anchor) in (2,3),'use a local Windows folder')
    target=root/('archive-'+local_name(name)[7:])
    valid(not os.path.lexists(target),'output already exists')
    valid(0<start_ms<stop_ms and stop_ms-start_ms<=31*86400000 and 1000<=slice_ms<=300000 and
          1<=limit<=500,'invalid range settings')
    args=dict(tag=tag,start_ms=start_ms,stop_ms=stop_ms,slice_ms=slice_ms,limit=limit)
    cursor=None
    lo=start_ms
    group=[]
    count=parts=empty=questionable=0
    identity=None
    with tempfile.TemporaryDirectory(dir=root) as folder:
        stage=Path(folder)/'data'
        stage.mkdir()
        path=stage/'samples.csv'
        with path.open('x',newline='',encoding='utf-8-sig') as file:
            writer=csv.writer(file,delimiter=';')
            writer.writerow(['source_ms','source_utc','value','quality','quality_code'])
            for page in range(1,20001):
                result=await call('runtime_archive_range',**args,cursor=cursor)
                valid(result.get('connection')=='connected' and result.get('index_state')=='indexed',
                      'Runtime or archive unavailable, restart export')
                key=(result['project_id'],result['project_version'],result['tag'],result['type'])
                if identity is None:identity=key
                valid(identity==key and key[2]==tag,'archive identity changed')
                hi=min(lo+slice_ms,stop_ms)
                valid(result['slice_start_ms']==lo and result['slice_stop_ms']==hi and
                      result['slice_offset']==len(group),'inconsistent archive bounds')
                proof=(result['slice_records'],result['slice_sha256'])
                if not group:expected=proof
                valid(expected==proof and 0<=proof[0]<=4096,'slice changed')
                chunk=result['samples']
                valid(len(chunk)<=limit and (chunk or proof[0]==0),'bad page')
                for row in chunk:
                    valid(lo<=row['source_ms']<hi and (not group or group[-1]['source_ms']<=row['source_ms']),
                          'out of order')
                    group.append(row)
                count+=len(chunk)
                valid(count==result['records_read'] and count<=1000000,'record limit or count mismatch')
                valid(len(group)<=proof[0] and result['slice_complete'] is (len(group)==proof[0]),'short slice')
                if result['slice_complete']:
                    valid(digest(group)==proof[1],'slice digest mismatch')
                    for row in group:
                        writer.writerow(csv_row(row))
                        questionable+=int(row['quality']!='good' or row['value'] is None)
                    parts+=1
                    empty+=int(not group)
                    group=[]
                    lo=hi
                cursor=result['next_cursor']
                if lo==stop_ms:
                    valid(result['complete'] and cursor is None,'unexpected continuation')
                    break
                valid(cursor and not result['complete'],'unfinished export')
            else:raise ValueError('too many pages, request a shorter period')
        with path.open('rb') as file:sha=hashlib.file_digest(file,'sha256').hexdigest()
        receipt=dict(repeat=args,records=count,pages=page,slices=parts,empty_slices=empty,
                     null_or_non_good=questionable,type=identity[3],sha256=sha)
        (stage/'receipt.json').write_text(json.dumps(receipt,indent=2,ensure_ascii=False),encoding='utf8')
        stage.rename(target)
    return target,receipt

async def main(params):
    async with connect(profile='runtime') as (_,call):
        folder,info=await export(call,**vars(params))
    print(json.dumps(dict(folder=folder.name,records=info['records'],sha256=info['sha256'])))

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    parser.add_argument('name')
    parser.add_argument('tag')
    parser.add_argument('start_ms',type=int)
    parser.add_argument('stop_ms',type=int)
    parser.add_argument('--slice-ms',type=int,default=300000)
    try:asyncio.run(main(parser.parse_args()))
    except Exception as exc:
        while isinstance(exc,BaseExceptionGroup) and exc.exceptions:exc=exc.exceptions[0]
        raise SystemExit(str(exc)[:240]) from None
