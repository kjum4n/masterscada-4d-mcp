"""Offline address calculations on supplied engineering rows. No transport or file access."""
from collections import defaultdict
from typing import Literal
from pydantic import BaseModel,ConfigDict,Field,StrictInt
from mcp.server.mcpserver.exceptions import ToolError
import re

def require(test,why):
    if not test:raise ToolError('Register map: '+why)

class Channel(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    name:str=Field(min_length=1,max_length=80)
    region:Literal['COILS','DISCRETE_INPUTS','INPUT_REGISTERS','HOLDING_REGISTERS']
    address:StrictInt|str
    data_type:Literal['BOOL','INT','UINT','WORD','DINT','UDINT','DWORD','REAL','LINT','ULINT','LWORD','LREAL']

def offset(value):
    if isinstance(value,str):
        pair=re.fullmatch(r'([0-9]{1,5})\s*\((0[xX][a-fA-F0-9]{1,4})\)',value)
        if pair:
            require(int(pair[1])==int(pair[2],16),'DEC or 0xHEX pair disagrees')
            value=pair[1]
        require(re.fullmatch('(?:[0-9]{1,5}|0[xX][0-9a-fA-F]{1,4})',value),'expected DEC or 0xHEX offset')
        value=int(value,16 if value.lower().startswith('0x') else 10)
    require(type(value)==int and 0<=value<=65535,'address outside 0..65535')
    return value

def width(row):
    return {'DINT':2,'UDINT':2,'DWORD':2,'REAL':2,'LINT':4,'ULINT':4,'LWORD':4,'LREAL':4}.get(row.data_type,1)

def check_names(rows):
    require(1<=len(rows)<=512,'select 1..512 channels for one module')
    for r in rows:
        require(r.name.isprintable() and r.name.strip()==r.name and r.name[0] not in '=+-@','invalid channel name')
        require((r.data_type=='BOOL')==(r.region in ('COILS','DISCRETE_INPUTS')),'incompatible type and region')
    require(len(set(r.name.casefold() for r in rows))==len(rows),'duplicate channel name')

def evaluate(rows,align32,addresses):
    issues=[]
    totals=defaultdict(int)
    occupied=defaultdict(list)
    details=[]
    def issue(code,name,**extra):
        totals[code]+=1
        if len(issues)<80:issues.append(dict(code=code,name=name,**extra))
    for row,start in zip(rows,addresses,strict=True):
        size=width(row)
        end=start+size-1
        details.append(dict(name=row.name,region=row.region,data_type=row.data_type,address=start,last=end,
            hex_address=f'0x{start:04X}' if 0<=start<=65535 else None,width=size))
        if start<0 or end>65535:issue('out_of_range',row.name)
        if align32 and size==2 and start%2:issue('unaligned_32',row.name)
        previous=set()
        for address in range(start,end+1):
            slots=occupied[(row.region,address)]
            for other in slots:
                if other not in previous:issue('overlap',row.name,other=other,address=address,region=row.region)
                previous.add(other)
            slots.append(row.name)
    return dict(valid=not totals,counts=dict(totals),issues=issues,issues_truncated=sum(totals.values())>80,
                rows=details,scope='One supplied module, zero-based offsets per region. Overlaps require review, including intentional aliases.')

def audit(rows,align32=False):
    check_names(rows)
    return evaluate(rows,align32,[offset(r.address) for r in rows])

def move(rows,selected,mode,start,step,delta,align32):
    check_names(rows)
    require(1<=len(selected)<=len(rows) and len(set(selected))==len(selected),'select distinct names')
    index={r.name:i for i,r in enumerate(rows)}
    require(all(k in index for k in selected),'unknown channel')
    chosen=[index[k] for k in selected]
    require(len({rows[i].region for i in chosen})==1,'select channels in one region')
    old=[offset(r.address) for r in rows]
    new=old[:]
    if mode=='add':
        require(start is None and step is None and type(delta)==int and -65535<=delta<=65535,'add requires only delta')
        for i in chosen:new[i]+=delta
    else:
        require(mode in ('pack','stride') and start is not None and delta is None,'start required, no delta')
        require((mode=='pack' and step is None) or (mode=='stride' and type(step)==int and 1<=step<=65535),
                'positive step for stride only')
        cursor=offset(start)
        for i in chosen:
            size=width(rows[i])
            if mode=='pack' and align32 and size==2:cursor+=cursor%2
            new[i]=cursor
            cursor+=step if mode=='stride' else size
    before=evaluate(rows,align32,old)
    after=evaluate(rows,align32,new)
    return dict(before_counts=before['counts'],after=after,
        changes=[dict(name=rows[i].name,before=old[i],after=new[i]) for i in chosen if old[i]!=new[i]],
        proposed=[r.model_dump()|dict(address=n) for r,n in zip(rows,new)] if after['valid'] else None,
        order='Selected names in supplied order. All supplied channels were checked.',saved=False)

def table_review(text,align32=False):
    import csv
    from io import StringIO
    from pydantic import ValidationError
    require(0<len(text)<=200000 and '\x00' not in text,'expected bounded tabular text')
    reader=csv.reader(StringIO(text.removeprefix('\ufeff')),delimiter='\t',strict=True)
    columns={'имя канала':'name','регион':'region','адрес':'address','тип в устройстве':'data_type',
             'name':'name','region':'region','address':'address','data_type':'data_type'}
    extras={'тип в scada','доступ','тип строки','шкала','комментарий'}
    try:
        header=[v.strip().casefold() for v in next(reader)]
        require(4<=len(header)<=9 and all(h in columns or h in extras for h in header),'unsupported header')
        keys=[columns.get(h,h) for h in header]
        require(len(keys)==len(set(keys)) and set(columns.values())<=set(keys),'missing or duplicate column')
        channels=[]
        errors=[]
        for i,cells in enumerate(reader,2):
            require(i<=513,'select up to 512 rows')
            if len(cells)!=len(header):
                errors.append(dict(row=i,code='column_count'))
                continue
            entry={k:v.strip() for k,v in zip(keys,cells) if k in columns.values()}
            entry['region']=entry['region'].upper().replace('INPUTS_REGISTERS','INPUT_REGISTERS')
            typ=entry['data_type'].upper()
            entry['data_type']={'FLOAT':'REAL','DOUBLE':'LREAL'}.get(typ,typ)
            try:
                item=Channel.model_validate(entry)
                check_names([item])
                channels.append(item.model_copy(update=dict(address=offset(item.address))))
            except ValidationError:errors.append(dict(row=i,code='invalid_name_region_or_type'))
            except ToolError as e:errors.append(dict(row=i,code=str(e)))
    except (csv.Error,StopIteration):raise ToolError('Register map: malformed TSV') from None
    result=dict(ignored=[h for h in header if h in extras],row_errors=errors[:50],error_count=len(errors),
                scope='Only name, region, offset and device type. Not a project import or round-trip export.')
    if errors:return dict(result,valid=False,rows=None,audit=None)
    diagnostic=audit(channels,align32)
    return dict(result,valid=diagnostic['valid'],rows=[row.model_dump() for row in channels],audit=diagnostic)

def compare_maps(before,after,align32=False):
    original=audit(before,align32)
    revised=audit(after,align32)
    old={x['name'].casefold():x for x in original['rows']}
    new={x['name'].casefold():x for x in revised['rows']}
    keys=('name','region','address','data_type','width')
    changed=[]
    for name,x in old.items():
        if name in new:
            y=new[name]
            diff={k:dict(before=x[k],after=y[k]) for k in keys if x[k]!=y[k]}
            if diff:changed.append(dict(name=x['name'],changes=diff))
    return dict(added=[x['name'] for n,x in new.items() if n not in old],
                removed=[x['name'] for n,x in old.items() if n not in new],
                changed=changed,unchanged=len(old.keys()&new.keys())-len(changed),
                before_counts=original['counts'],after_counts=revised['counts'],valid=revised['valid'],
                issues=revised['issues'],issues_truncated=revised['issues_truncated'],
                scope='Matched by case-insensitive name. Region, address and device type only. No rename inference.')
