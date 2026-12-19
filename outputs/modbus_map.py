"""Offline address calculations on supplied rows and stored project settings. No device transport."""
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

def stored_maps(q):
    """Read only the three stored addressing fields. Do not infer any driver defaults."""
    kinds=dict(q("select name,typeid from types"))
    required=('MasterSCADA.System.Channel','MasterSCADA.System.ChannelSettings','MasterSCADA.System.Setting')
    if any(k not in kinds for k in required):return {},0
    own=kinds['Own']
    parents=q("""select first 32001 i.itemid,t.name,l.sourceid
from items i join types t on t.typeid=i.typeid
left join links l on l.targetid=i.itemid and l.typeid=?
where t.name in ('MasterSCADA.System.Channel','MasterSCADA.System.ChannelGroup','GroupItem',
                 'MasterSCADA.System.IOModule','MasterSCADA.System.IOModuleType')""",own)
    require(len(parents)<=32000,'too many channel owners')
    settings=q("""select first 32001 c.itemid,k."VALUE",substring(v."VALUE" from 1 for 48)
from items c join links h on h.sourceid=c.itemid and h.typeid=?
join items s on s.itemid=h.targetid and s.typeid=?
join links a on a.sourceid=s.itemid and a.typeid=?
join items z on z.itemid=a.targetid and z.typeid=?
join propsstr k on k.itemid=z.itemid and k.typeid=?
left join propsstr v on v.itemid=z.itemid and v.typeid=?
where c.typeid=? and k."VALUE" in ('Region','Address','DataType')""",
        own,kinds['MasterSCADA.System.ChannelSettings'],own,kinds['MasterSCADA.System.Setting'],
        kinds['RefName'],kinds['MasterSCADA.Var.InitialValue'],kinds['MasterSCADA.System.Channel'])
    require(len(settings)<=32000,'too many channel fields')
    return module_maps(parents,settings)

def module_maps(parents,settings):
    nodes=defaultdict(list)
    props=defaultdict(lambda:defaultdict(list))
    for i,kind,parent in parents:nodes[i].append((kind,parent))
    for i,k,v in settings:props[i][k].append(v)
    modules=defaultdict(dict)
    orphaned=0
    owners={'MasterSCADA.System.IOModule':'module','MasterSCADA.System.IOModuleType':'module_type'}
    for i,rows in nodes.items():
        if rows[0][0]!='MasterSCADA.System.Channel':continue
        parent=i
        seen=set()
        for _ in range(64):
            if parent in seen or len(nodes.get(parent,()))!=1:break
            seen.add(parent)
            kind,up=nodes[parent][0]
            if kind in owners:
                modules[(parent,owners[kind])][i]=props[i]
                break
            if parent!=i and kind not in ('GroupItem','MasterSCADA.System.ChannelGroup'):break
            parent=up
        else:parent=None
        if set(props[i])=={'Region','Address','DataType'} and (parent is None or
                len(nodes.get(parent,()))!=1 or nodes[parent][0][0] not in owners):orphaned+=1
    return {key:rows for key,rows in modules.items() if any(len(fields)==3 for fields in rows.values())},orphaned

def map_report(index,module,include_types,align32,page_offset,limit):
    from pydantic import ValidationError
    maps,orphans=index
    require(0<=page_offset<=32000 and 1<=limit<=100,'invalid catalog page')
    def explicit(fields):
        return all(len(fields.get(k,[]))==1 and fields[k][0] is not None for k in ('Region','Address','DataType'))
    entries=[dict(id=i,kind=kind,channels=len(data),explicit_fields_count=sum(explicit(x) for x in data.values()))
             for (i,kind),data in sorted(maps.items())
             if include_types or kind=='module']
    types=sum(key[1]=='module_type' for key in maps)
    catalog=dict(module_count=len(maps)-types,module_type_count=types,unresolved_owners=orphans,
                 scope='Stored Region, Address and DataType fields only. Module types are templates. No inherited defaults, network, or device validation.')
    if module is None:
        return dict(catalog,items=entries[page_offset:page_offset+limit],more=page_offset+limit<len(entries),total=len(entries))
    found=[x for x in entries if x['id']==module]
    require(len(found)==1,'unknown module or excluded module type')
    item=found[0]
    data=maps[module,item['kind']]
    require(1<=len(data)<=512,'select a module of up to 512 channels')
    accepted=[]
    skipped=[]
    for i,fields in sorted(data.items()):
        missing=[k for k in ('Region','Address','DataType') if len(fields.get(k,[]))!=1 or fields[k][0] is None]
        if missing:
            skipped.append(dict(id=i,reason='missing_or_ambiguous',fields=missing))
            continue
        try:
            row=Channel(name='Channel_'+str(i),region=fields['Region'][0],address=offset(fields['Address'][0]),
                        data_type=fields['DataType'][0])
            check_names([row])
        except (ToolError,ValidationError):
            skipped.append(dict(id=i,reason='unsupported_literal_or_type'))
            continue
        accepted.append(row)
    result=audit(accepted,align32) if accepted else None
    complete=bool(accepted) and not skipped and not orphans
    return dict(catalog,module=item,complete=complete,passed=bool(complete and result['valid']),
                accepted=len(accepted),skipped=skipped,audit=result,
                channels=[r.model_dump() for r in accepted])

def native_map(revision,module,include_types,align32,offset,limit,read_db):
    if __package__:from . import native_workspace as w
    else:import native_workspace as w
    with w.store.editor_lock():
        h=w.active(revision)
        with w.n.scratch(w.n.directory(revision),h['files']) as job:
            with read_db(next(w.n.directory(job).glob('*.fdb'))) as q:
                result=map_report(stored_maps(q),module,include_types,align32,offset,limit)
    return dict(revision=revision,**result)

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
