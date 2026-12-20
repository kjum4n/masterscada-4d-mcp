"""Compare successful instance history reads with immutable archive snapshots."""
from typing import Literal,Annotated
from math import isfinite
import struct
from pydantic import Field,StrictInt
if __package__:from . import periods as p,matrix
else:import periods as p,matrix
check=p.check
Hash=Annotated[str,Field(pattern='^[a-f0-9]{64}$')]
class Series(p.Strict):
    alias:str=Field(pattern='^[A-Za-z][A-Za-z0-9_]{0,47}$')
    instance_id:StrictInt=Field(gt=0,lt=2**63)
    field:str=Field(pattern='^[A-Za-zА-Яа-яЁё_][A-Za-zА-Яа-яЁё_0-9]{0,63}$')
    type:Literal['BOOL','INT','DINT','REAL','LREAL']
    records:StrictInt=Field(ge=1,le=4096)
    time_sha256:Hash
    values_sha256:Hash

class Receipt(p.Strict):
    version:Literal['instance-v1']
    project_id:str=Field(min_length=1,max_length=40)
    runtime_version:str=Field(pattern='^[0-9]{1,12}$')
    start_ms:StrictInt=Field(gt=0,lt=253402300799000)
    end_ms:StrictInt=Field(gt=0,lt=253402300799000)
    series:list[Series]=Field(min_length=1,max_length=6)
    receipt_id:Hash

def encode(v,typ):
    if typ=='BOOL':
        if type(v) in (bool,int,float) and v in (0,1):return bool(v)
    elif type(v) in (int,float) and abs(v)<=1.7976931348623157e308 and isfinite(v):
        if typ in ('INT','DINT'):
            n=32768 if typ=='INT' else 2147483648
            if -n<=v<n and int(v)==v:return int(v)
        else:
            try:return struct.pack('>f' if typ=='REAL' else '>d',v or 0).hex()
            except (OverflowError,struct.error):pass
    return None

def seal(profile,points,start,end):
    series=[]
    for tag,rows in points.items():
        owner,field=profile['instance_archives'][tag]
        typ=profile['tags'][tag][1]
        times=[x['source_ms'] for x in rows]
        values=[encode(x['value'],typ) for x in rows]
        check(1<=len(times)<=4096 and all(x['quality_code']==0 for x in rows)
              and len(set(times))==len(times) and None not in values,'requires unique good samples')
        series.append(dict(alias=tag,instance_id=owner,field=field,type=typ,records=len(rows),
                           time_sha256=matrix.signature(times),values_sha256=matrix.signature(values)))
    body=dict(version='instance-v1',project_id=profile['project_id'],runtime_version=profile['version'],
              start_ms=start,end_ms=end,series=series)
    return Receipt(**body,receipt_id=matrix.signature(body)).model_dump()

def compare(db,item,start,end):
    ids=db.execute('select id from items where itemid=? and path=? collate binary limit 2',
                   (item.instance_id,item.field)).fetchall()
    base=dict(alias=item.alias,instance_id=item.instance_id,field=item.field,expected=item.records)
    if len(ids)!=1:return dict(base,passed=False,issues=['ambiguous_field' if ids else 'missing_field'])
    key=ids[0][0]
    check(type(key) is int and key>0,'invalid archive key')
    epoch=116444736000000000
    lo,hi=epoch+start*10000,epoch+(end+1)*10000
    rows=db.execute("""select source_time,value,status_code from data_raw where archive_itemid=? and layer=0
                       and source_time>=? and source_time<? order by source_time limit 4097""",(key,lo,hi)).fetchall()
    if len(rows)>4096:return dict(base,passed=False,issues=['too_many_records'])
    skipped=db.execute("""select 1 from skipped_data_regions where archive_itemid=? and layer=0
                          and t_start<? and t_end>=? limit 1""",(key,hi,lo)).fetchone()
    check(all(type(t) is int and lo<=t<hi for t,_,_ in rows),'invalid archive time')
    times=[(t-epoch)//10000 for t,_,_ in rows]
    values=[encode(v,item.type) for _,v,_ in rows]
    issues=[]
    if skipped:issues.append('skipped_region')
    if len(rows)!=item.records:issues.append('count_mismatch')
    if any(type(s) is not int or s!=0 for _,_,s in rows):issues.append('quality_mismatch')
    if len(set(times))!=len(times):issues.append('ambiguous_millisecond')
    if matrix.signature(times)!=item.time_sha256:issues.append('time_mismatch')
    if None in values or matrix.signature(values)!=item.values_sha256:issues.append('value_mismatch')
    return dict(base,passed=not issues,issues=issues,archive_id=key,records=len(rows))

def verify(key,digest,receipt):
    check(receipt.receipt_id==matrix.signature(receipt.model_dump(exclude={'receipt_id'})),'receipt changed')
    check(receipt.project_id==p.store.DEMO_GUID and 1000<=receipt.end_ms-receipt.start_ms<=300000,'unexpected receipt window or project')
    items=receipt.series
    check(len(items)==len({r.alias for r in items})==len({(r.instance_id,r.field.casefold()) for r in items}),'duplicate receipt channel')
    def read(db):
        check(any(c[1].lower()=='path' for c in db.execute('pragma table_info(items)')),'archive lacks field paths')
        checks=[compare(db,item,receipt.start_ms,receipt.end_ms) for item in items]
        return dict(checks=checks,passed=all(row['passed'] for row in checks),receipt_id=receipt.receipt_id,
                    scope='Alias and type supplied by local receipt. Checks good quality, ordered values and UTC milliseconds only. No authentication or proof of revision identity.')
    result=p.archive_read(p.archive_file(key),read)
    check(result['archive_sha256']==digest,'archive changed')
    check(str(result['project_guid']).lower()==receipt.project_id,'different archive project')
    return result

Alias=Annotated[str,Field(pattern='^[A-Za-z][A-Za-z0-9_]{0,47}$')]
Identity=Annotated[StrictInt,Field(gt=0,lt=2**63)]
PathName=Annotated[str,Field(pattern='^[A-Za-zА-Яа-яЁё_][A-Za-zА-Яа-яЁё_0-9]{0,63}$')]
class Fragment(p.Strict):
    tags:dict[Alias,Annotated[tuple[Identity,Literal['INT','DINT','REAL','LREAL','BOOL']],Field(strict=False)]]=Field(min_length=1,max_length=32)
    instance_archives:dict[Alias,Annotated[tuple[Identity,PathName],Field(strict=False)]]=Field(max_length=32)

def preflight(key,digest,fragment,reference=None):
    from collections import Counter
    def counts(f):
        return (Counter(i for i,_ in f.tags.values()),
                Counter((owner,path.casefold()) for owner,path in f.instance_archives.values()))
    if reference:
        ids,pairs=counts(reference)
        check(reference.tags.keys()==reference.instance_archives.keys() and max(ids.values())==1 and
              max(pairs.values())==1 and not set(ids).intersection(i for i,_ in pairs),'invalid reference fragment')
    ids,pairs=counts(fragment)
    def read(db):
        check(any(c[1].lower()=='path' for c in db.execute('pragma table_info(items)')),'archive lacks field paths')
        names=set(fragment.tags)|set(fragment.instance_archives)
        if reference:names.update(reference.tags)
        rows=[]
        for label in sorted(names):
            issues=[]
            live=fragment.tags.get(label)
            location=fragment.instance_archives.get(label)
            archive_id=None
            if not live:issues.append('missing_tag')
            elif ids[live[0]]!=1:issues.append('duplicate_live_id')
            if not location:issues.append('missing_location')
            else:
                owner,field=location
                if owner in ids:issues.append('owner_is_live_id')
                if pairs[owner,field.casefold()]!=1:issues.append('duplicate_location')
                found=db.execute('select id from items where itemid=? and path=? collate binary limit 2',location).fetchall()
                if not found:issues.append('missing_field')
                elif len(found)>1:issues.append('ambiguous_field')
                else:
                    i=found[0][0]
                    check(type(i) is int and i>0,'invalid archive key')
                    if len(db.execute('select 1 from items where id=? limit 2',(i,)).fetchall())!=1:
                        issues.append('ambiguous_archive_id')
                    else:archive_id=i
            if reference:
                if label not in reference.tags:issues.append('extra_alias')
                else:
                    if live and live!=reference.tags[label]:issues.append('tag_changed')
                    if location and location!=reference.instance_archives[label]:issues.append('location_changed')
            rows.append(dict(alias=label,archive_id=archive_id,issues=issues,passed=not issues))
        return dict(checks=rows,passed=all(x['passed'] for x in rows),compared_reference=reference is not None,
                    scope='Closed demo catalog only. Without an independent reference this cannot validate live IDs, types or alias ownership. Does not verify sample quality or connect to Runtime.')
    result=p.archive_read(p.archive_file(key),read)
    check(result['archive_sha256']==digest,'archive changed')
    check(str(result['project_guid']).lower()==p.store.DEMO_GUID,'different archive project')
    return result
