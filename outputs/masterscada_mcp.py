"""Offline MasterSCADA 4D reader with isolated C# editing of Examples."""
from pathlib import Path
from zipfile import ZipFile
from xml.etree import ElementTree as ET

import msgpack
from mcp.server.mcpserver import MCPServer

from collections import OrderedDict
from mcp.types import ToolAnnotations
READ_ONLY=ToolAnnotations(readOnlyHint=True,destructiveHint=False,idempotentHint=True,openWorldHint=False)

server = MCPServer("masterscada_offline")

def read(path, details=True):
    p = Path(path)
    if not p.is_absolute() or p.drive.startswith(chr(92)*2) or p.suffix.lower() not in (".zip",".ms4proj"):
        raise ValueError("Expected absolute local .zip or .ms4proj path")
    if (p.parent!=lab.parent/'fixtures' or p.resolve()!=p or not p.is_file()
            or p.stat().st_nlink!=1 or p.stat().st_size>512*1024**2):
        raise ToolError("Place an independent demo archive in work/dev8/fixtures")
    with ZipFile(p) as z:
        def member(suffix,limit):
            found = [i for i in z.infolist() if i.filename.endswith(suffix) and not i.filename.endswith("_trans"+suffix)]
            if len(found)!=1 or found[0].file_size>limit:
                raise ValueError("Missing, ambiguous or oversized "+suffix)
            return z.read(found[0])
        xml=ET.fromstring(member("info.xml",262144))
        if xml.tag!="PersistProjectInfo":
            raise ValueError("Unsupported project")
        meta={k:xml.findtext(k) for k in ("ProjectName","TypeName","ProjectConfiguration","StoreTypeName","ProjectVersion","ProjectChange")}
        if meta["StoreTypeName"]!="Binary":
            meta["scope"]="metadata only"
            return meta,{},[]
        def rows(key,width):
            data=member("_"+key+".ms4proj",32*1024**2)
            stream=msgpack.Unpacker(strict_map_key=False)
            stream.feed(data)
            pos=0
            while pos<len(data):
                yield tuple([stream.unpack() for _ in range(width)])
                pos=stream.tell()
        types={i:name for i,_,name,_ in rows("types",4)}
        nodes={i:dict(id=i,type=types.get(t,str(t))) for i,t in rows("items",2)}
        links=[(a,b,types.get(t,str(t))) for a,b,t in rows("links",3)]
        meta.update(items=len(nodes),links=len(links),types=len(types))
        if details:
            for i,t,_,value in rows("props_str",4):
                key=types.get(t)
                if i in nodes and key in ("DisplayName","RefName") and isinstance(value,str):
                    nodes[i][key]=value[:512]
            for a,b,t in links:
                if t=="Own" and b in nodes:
                    nodes[b]["parent"]=a
        return meta,nodes,links

@server.tool(annotations=READ_ONLY)
def project_info(path:str)->dict:
    """Read an independent demo archive in work/dev8/fixtures. FirebirdStore supports metadata only."""
    return read(path,False)[0]

@server.tool(annotations=READ_ONLY)
def find_objects(path:str,query:str="",parent:int|None=None,offset:int=0)->dict:
    """Search Binary items by name, type or ID. Optional direct Own parent filter."""
    meta,nodes,_=read(path)
    if 'scope' in meta: raise ValueError(meta['scope'])
    q=query.casefold()
    hits=[n for n in nodes.values() if (parent is None or n.get("parent")==parent)
          and (str(n["id"])==q or any(q in n.get(k,"").casefold() for k in ("DisplayName","RefName","type")))]
    start=max(0,offset)
    return dict(project=meta,total=len(hits),results=hits[start:start+50])

@server.tool(annotations=READ_ONLY)
def object_links(path:str,item_id:int,offset:int=0)->dict:
    """List incoming and outgoing Binary links including ownership, 50 per page."""
    meta,nodes,links=read(path)
    if item_id not in nodes:
        raise ValueError(meta.get("scope","Unknown item ID"))
    hits=[(a,b,t) for a,b,t in links if item_id in (a,b)]
    start=max(0,offset)
    return dict(item=nodes[item_id],total=len(hits),results=[
        dict(source=a,target=b,kind=t,neighbor=nodes.get(b if a==item_id else a))
        for a,b,t in hits[start:start+50]])

import os
from contextlib import contextmanager
if __package__:
    from . import demo_store as store
else:
    import demo_store as store
from hashlib import sha256
lab,root,editor_lock,current,invoke=store.lab,store.root,store.editor_lock,store.current,store.invoke
import fdb

engine=lab/'bin'/'fb_x64'
dll_dir=None

@contextmanager
def snapshot(project):
    if project!='demo':
        raise ToolError("Only project='demo' is supported")
    with editor_lock():
        _,src,base=store.require_current(None)
        with read_snapshot(src,base) as q:
            yield q

@contextmanager
def read_snapshot(src,base):
    with tempfile.TemporaryDirectory(dir=lab) as tmp:
        dest=Path(tmp)/"read.fdb"
        shutil.copyfile(src/"Examples.fdb",dest)
        if store.sha(dest)!=store.sha(src/"Examples.fdb") or store.digest(src)!=base['sha256']:
            raise ToolError("Source changed while copying")
        with read_db(dest) as q:
            yield q

@contextmanager
def read_db(path):
    global dll_dir
    if dll_dir is None:
        dll_dir=os.add_dll_directory(str(engine))
        fdb.load_api(str(engine/'fbembed.dll'))
    db=fdb.connect(database=str(path).encode('mbcs'),user='SYSDBA',charset='UTF8')
    try:
        db.begin(tpb=fdb.ISOLATION_LEVEL_READ_COMMITED_RO)
        def q(sql,*args):
            return db.cursor().execute(sql,args).fetchall()
        if q('select mon$read_only from mon$transactions where mon$transaction_id=current_transaction')!=[(1,)]:
            raise RuntimeError('Not a read-only transaction')
        yield q
    finally:
        db.close()

def describe(q,i):
    rows=q('select t.name from items i join types t on i.typeid=t.typeid where i.itemid=?',i)
    if not rows:
        return dict(id=i)
    data=dict(id=i,type=rows[0][0])
    data.update(q("""select t.name,substring(p."VALUE" from 1 for 240) from propsstr p
        join types t on t.typeid=p.typeid where p.itemid=? and t.name in ('DisplayName','RefName','MasterSCADA.Var.Type')""",i))
    return data

@server.tool(annotations=READ_ONLY)
def fb_summary(project:str)->dict:
    """Count records in a trusted local copy. Use project='demo'."""
    with snapshot(project) as q:
        counts={t:q('select count(*) from '+t)[0][0] for t in ('items','links','types')}
        counts['by_type']=dict(q("""select t.name,count(*) from items i join types t on t.typeid=i.typeid
            where t.name='MasterSCADA.View.Screen' or t.name containing 'POUAlgoritm' group by t.name"""))
        return counts

@server.tool(annotations=READ_ONLY)
def fb_objects(project:str,type_name:str='MasterSCADA.View.Screen',offset:int=0)->dict:
    """List 25 objects by exact internal type in a project copy."""
    with snapshot(project) as q:
        ids=q('select first 25 skip ? i.itemid from items i join types t on t.typeid=i.typeid where t.name=? order by i.itemid',max(offset,0),type_name)
        return dict(items=[describe(q,i) for i, in ids])

@server.tool(annotations=READ_ONLY)
def fb_object(project:str,item_id:int,offset:int=0)->dict:
    """Read object, Own ancestry and 25 adjacent links in a project copy."""
    with snapshot(project) as q:
        node=describe(q,item_id)
        if 'type' not in node:
            raise ValueError('Item not found')
        seen={item_id}
        chain=[]
        i=item_id
        for _ in range(64):
            parents=q("select first 1 l.sourceid from links l join types t on t.typeid=l.typeid where l.targetid=? and t.name='Own'",i)
            if not parents or parents[0][0] in seen:
                break
            i=parents[0][0]
            seen.add(i)
            chain.append(describe(q,i))
        links=q("""select first 25 skip ? l.sourceid,l.targetid,t.name from links l join types t on t.typeid=l.typeid
            where l.sourceid=? or l.targetid=? order by 1,2,3""",max(offset,0),item_id,item_id)
        return dict(item=node,ancestors=chain,links=[
            dict(source=a,target=b,kind=k,neighbor=describe(q,b if a==item_id else a),
                 **(dict(value_source=b,value_target=a) if k=='MasterSCADA.ReadValue' else {}))
            for a,b,k in links])

import json
import re
import shutil
import struct
import tempfile
from typing import Literal
from pydantic import BaseModel, ConfigDict, StrictBool, StrictInt, StrictFloat
from mcp.server.mcpserver.exceptions import ToolError


Types = Literal['BOOL', 'INT', 'DINT', 'REAL']

class Parameter(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    name: str
    type: Types
    value: bool | int | float

def valid_name(name):
    if not re.fullmatch(r'[A-Za-zА-Яа-яЁё_][A-Za-zА-Яа-яЁё_0-9 -]{0,63}',name) or name != name.strip():
        raise ToolError('Use 1–64 Russian or Latin letters, digits, underscores, spaces or hyphens; start with a letter or underscore')
    return name

def normalize(p):
    v = p.value
    if p.type == 'BOOL':
        if type(v) is not bool:
            raise ToolError('BOOL requires true or false')
    elif p.type in ('INT','DINT'):
        limit = 32768 if p.type == 'INT' else 2147483648
        if type(v) is not int or not -limit <= v < limit:
            raise ToolError(f'{p.type} requires an integer from {-limit} to {limit-1}')
    else:
        if type(v) not in (int,float) or not -3.40282346e38 <= v <= 3.40282346e38:
            raise ToolError('REAL requires a finite float32 value')
        if v and struct.unpack('f',struct.pack('f',v))[0] == 0:
            raise ToolError('REAL underflow')
    return dict(name=valid_name(p.name),type=p.type,value=str(v))

LibraryType = Literal['Насос','Воздуходувка','Мешалка','Шнек','Конвейер','Задвижка']

class Graphic(BaseModel):
    model_config = ConfigDict(extra='forbid',strict=True)
    name: str
    kind: Literal['Прямоугольник','Овал','Треугольник','Текст','Кнопка','Кнопка с фиксацией']
    x: int
    y: int
    width: int
    height: int
    fill: str = '#00000000'
    text: str = ''
    color: str = '#FF17314A'
    font_size: int = 18

def argb(value):
    if not re.fullmatch(r'#[0-9A-Fa-f]{6}(?:[0-9A-Fa-f]{2})?',value):
        raise ToolError('Use #RRGGBB or #AARRGGBB')
    return ('#FF'+value[1:] if len(value)==7 else value).upper()

def clean_graphic(g,w,h):
    valid_name(g.name)
    if min(g.x,g.y)<0 or min(g.width,g.height)<1 or g.x+g.width>w or g.y+g.height>h:
        raise ToolError('Element outside window: '+g.name)
    if g.kind in ('Текст','Кнопка','Кнопка с фиксацией'):
        if not g.text.strip() or len(g.text)>256 or not g.text.isprintable() or not 6<=g.font_size<=180:
            raise ToolError('Invalid text or font size')
    elif g.text or 'color' in g.model_fields_set or 'font_size' in g.model_fields_set:
        raise ToolError('Text attributes require a label or button')
    if g.kind!='Текст' and argb(g.fill).startswith('#00'):
        raise ToolError('Shape requires visible fill')
    return dict(**g.model_dump(exclude={'color','fill'}),color=argb(g.color),fill=argb(g.fill))

class Binding(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    source:list[str]
    element:str
    property:Literal['visible','text','mode']

class Command(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    element:str
    target:list[str]

class Step(BaseModel):
    commands:list[Command]=[]
    model_config = ConfigDict(extra='forbid',strict=True)
    op: Literal['object','parameter','group','link','instance','screen','bind','commands','startup','isolate_example']
    bindings:list[Binding]=[]
    template: LibraryType | None = None
    width: int = 1280
    height: int = 720
    background: str = '#FFFFFF'
    elements: list[Graphic] = []
    name: str | None = None
    parent: list[str] = []
    parameters: list[Parameter] = []
    source: list[str] = []
    target: list[str] = []

def path_parts(parts,minimum=0):
    if not minimum <= len(parts) <= 32:
        raise ToolError('Invalid path depth')
    return [valid_name(part) for part in parts]

def clean_step(step):
    common={'name','parent'}
    allowed={
        'object':common|{'parameters'},'parameter':common|{'parameters'},'group':common,
        'link':{'source','target'},'instance':common|{'template'},
        'screen':common|{'elements','width','height','background'},
        'commands':common|{'commands'},'bind':common|{'bindings'},
        'startup':common,'isolate_example':set()}
    invalid=step.model_fields_set-allowed[step.op]-{'op'}
    if invalid:
        raise ToolError('Unexpected options for '+step.op+': '+', '.join(sorted(invalid)))
    if step.op!='screen' and step.model_fields_set.intersection({'elements','width','height','background'}):
        raise ToolError('Window options require screen')
    if step.op!='instance' and step.template is not None:
        raise ToolError('Template requires instance')
    if step.op=='isolate_example':
        if step.model_fields_set!={'op'}:
            raise ToolError('isolate_example accepts no options')
        return dict(op='isolate_example')
    if step.op=='commands':
        if not step.name or step.source or step.target or step.bindings or step.parameters or not 1<=len(step.commands)<=128:
            raise ToolError('Specify window, parent and 1–128 button commands')
        if (len({c.element.casefold() for c in step.commands})!=len(step.commands) or
                len({tuple(map(str.casefold,c.target)) for c in step.commands})!=len(step.commands)):
            raise ToolError('Duplicate button or target')
        return dict(op='commands',name=valid_name(step.name),parent=path_parts(step.parent,1),
                    commands=[dict(element=valid_name(c.element),target=path_parts(c.target,3)) for c in step.commands])
    if step.commands:
        raise ToolError('Commands require commands step')
    if step.op=='startup':
        if not step.name or step.source or step.target or step.bindings or step.parameters:
            raise ToolError('Specify only a window and its owner')
        return dict(op='startup',name=valid_name(step.name),parent=path_parts(step.parent,1))
    if step.op=='bind':
        if not step.name or step.source or step.target or step.parameters or not 1<=len(step.bindings)<=128:
            raise ToolError('Provide a window name, owner and 1–128 inputs')
        if len({(b.element.casefold(),'text' if b.property=='mode' else b.property) for b in step.bindings})!=len(step.bindings):
            raise ToolError('Duplicate element property')
        return dict(op='bind',name=valid_name(step.name),parent=path_parts(step.parent,1),
                    bindings=[dict(source=path_parts(b.source,2),element=valid_name(b.element),property=b.property) for b in step.bindings])
    if step.bindings:
        raise ToolError('Bindings require bind')
    if step.op in ('instance','screen'):
        if not step.name or step.source or step.target or step.parameters:
            raise ToolError('Expected name and parent only with operation-specific options')
        result=dict(op=step.op,name=valid_name(step.name),parent=path_parts(step.parent))
        if step.op=='instance':
            if not step.template:
                raise ToolError('Choose a BaseObjects template')
            return dict(**result,template=step.template)
        if not step.parent or not (64<=step.width<=8192 and 64<=step.height<=8192):
            raise ToolError('Expected object path and window dimensions of 64–8192')
        if len(step.elements)>128 or len({e.name.casefold() for e in step.elements})!=len(step.elements):
            raise ToolError('Use up to 128 unique element names')
        return dict(**result,width=step.width,height=step.height,background=argb(step.background),
                    elements=[clean_graphic(e,step.width,step.height) for e in step.elements])
    if step.op=='link':
        if step.name is not None or step.parameters or step.parent:
            raise ToolError('Link requires source and target only')
        src=path_parts(step.source,2)
        dst=path_parts(step.target,2)
        if list(map(str.casefold,src))==list(map(str.casefold,dst)):
            raise ToolError('Self-link rejected')
        return dict(op='link',source=src,target=dst)
    if not step.name or step.source or step.target:
        raise ToolError('Node operation requires a name and no endpoints')
    if len(step.parameters)>32 or (step.op=='group' and step.parameters) or (step.op=='parameter' and not step.parameters):
        raise ToolError('Invalid parameter count for this operation')
    tags=[normalize(p) for p in step.parameters]
    if len({p['name'].casefold() for p in tags}) != len(tags):
        raise ToolError('Duplicate parameter names')
    return dict(op=step.op,name=valid_name(step.name),parent=path_parts(step.parent),parameters=tags)

def plan_row(index,s,r):
    action='create' if r.get('created') else 'extend' if r.get('added') else 'unchanged'
    target=s.get('parent',[])+([s['name']] if 'name' in s else [])
    if s['op']=='isolate_example':
        target=['Объект 1']
        if r.get('added'):
            action='disable_execution'
    if s['op']=='link':
        target=s['target']
    return dict(step=index,op=s['op'],action=action,path=target,added=r.get('added',[]),
                **{k:s[k] for k in ('source','template','parameters','bindings','commands','width','height','background') if s.get(k)})

def edit_demo(project,steps,single=True,*,preview=False,expected=None,plan_id=None,include_diff=False,expected_content_id=None,include_lint=False,lint_policy='off',scenario=None,source_revision=None,preview_window=False):
    if preview_window and not (preview and scenario is not None and include_diff and include_lint):
        raise ToolError('Screen inspection requires a complete scenario preview')
    if project!='demo':
        raise ToolError('Only the Examples demo is writable')
    if not 1<=len(steps)<=64:
        raise ToolError('Use 1 to 64 steps')
    normalized=[]
    for i,step in enumerate(steps,1):
        try:
            normalized.append(clean_step(step))
        except ToolError as exc:
            raise ToolError(f'Step {i} ({step.op}): {exc}') from exc
    req=dict(steps=normalized)
    with editor_lock():
        if source_revision is None:
            rev,src,base=store.require_current(expected)
            head=rev
        else:
            if not preview or scenario is None:
                raise ToolError('Historical scenarios are preview only')
            head,selected=store.snapshots([source_revision],expected)
            rev=source_revision
            src,base=selected[rev]
        scope=[store.VERSION,rev,base['sha256'],normalized]
        origin={}
        if scenario is not None:
            origin={k:scenario[k] for k in ('scenario','scenario_sha256')}
            scope.append(origin)
            if head!=rev:scope.append(['historical-preview',head])
        token=sha256(json.dumps(scope,
                                sort_keys=True,separators=(',',':')).encode()).hexdigest()
        if plan_id is not None and plan_id!=token:
            tool='demo_plan_scenario' if scenario is not None else 'demo_plan'
            raise ToolError('Stale plan or different steps. Run '+tool+' again.')
        with store.stage_from(src,base['sha256']) as stage:
            result=invoke(stage.name,'apply',req)
            changed=result['changed']
            rows=result['results']
            if len(rows)!=len(steps):
                raise ToolError('Missing result')
            plan=[plan_row(i,s,r) for i,(s,r) in enumerate(zip(normalized,rows),1)]
            changes=sum(p['action']!='unchanged' for p in plan)
            if bool(changes)!=changed:
                raise ToolError('Inconsistent change count')
            if changed:
                check=invoke(stage.name,'verify',req)
                def stable(items):
                    return [{k:v for k,v in row.items() if k not in ('created','added')} for row in items]
                if check['changed'] or stable(check['results'])!=stable(rows):
                    raise ToolError('Mismatch after reopening, revision discarded')
            proof={}
            target,record=src,base
            if changed and (not preview or include_lint or lint_policy!='off' or include_diff or expected_content_id is not None):
                target=store.folder_for(stage.name)
                record=dict(revision=stage.name,sha256=store.digest(target),version=store.metadata(target))
            if include_lint or lint_policy!='off':
                report=lint.analyze(snapshot_index(target,record,cache=not changed,diagnostic=True))
                lint.enforce(report,lint_policy)
                if preview:proof['lint']=lint.preview(report)
                else:proof.update(lint_policy=lint_policy,lint_summary=report['summary'])
            if include_diff or expected_content_id is not None:
                differences=[]
                if changed:
                    original=snapshot_index(src,base)
                    candidate=snapshot_index(target,record,cache=False)
                    differences=delta.compare(original,candidate)
                summary=delta.summarize(differences)
                if expected_content_id is not None and summary['content_id']!=expected_content_id:
                    raise ToolError('Content mismatch after reopening, revision discarded')
                proof['content_id']=summary['content_id']
                if preview:
                    proof['diff']=dict(summary=summary,sample=differences[:25],truncated=len(differences)>25)
            if preview:
                if preview_window:
                    index_data=candidate if changed else snapshot_index(src,base)
                    proof.update(window=presets.measured_window(graph.Graph(index_data),scenario),
                                 source_sha256=base['sha256'],source_version=base['version'],
                                 candidate_version=record['version'])
                if scenario is not None:proof.update(current=head,historical=rev!=head)
                return dict(project=project,status='preview',revision=rev,plan_id=token,
                            changed_steps=changes,plan=plan,verified=True,**proof)
            if changed:
                store.publish(stage,base,'apply',verified_hash=record['sha256'],
                              plan_id=token,steps=len(steps),changed_steps=changes,
                              operations=[s['op'] for s in normalized],**origin,**proof)
            return dict(project=project,revision=stage.name if changed else rev,
                        status='saved_and_reopened' if changed else 'already_exists',**proof,
                        **(rows[0] if single else dict(results=rows,previous=rev,changed_steps=changes,plan_id=token)))

if __package__:
    from . import demo_scenarios as presets, demo_doctor as doctor
else:
    import demo_scenarios as presets, demo_doctor as doctor


def scenario_steps(name):
    metadata,values=presets.read_spec(lab.parent,name)
    steps=[Step.model_validate(obj) for obj in values]
    return metadata,steps


@server.tool(annotations=READ_ONLY)
def demo_doctor(deep:StrictBool=False)->dict:
    """Read-only check of package files, Python dependencies, bundled scenario hashes, free space, isolated lab and current revision. deep=true hashes all committed snapshots. Does not start Firebird, .NET or Runtime."""
    return doctor.inspect_package(store,deep)


@server.tool(annotations=READ_ONLY)
def demo_scenarios()->dict:
    """List only packaged Examples scenarios, sizes and intended startup or execution changes. Does not open a project."""
    choices=[]
    for name in presets.SPECS:
        metadata,steps=scenario_steps(name)
        for step in steps:clean_step(step)
        choices.append(metadata)
    return dict(server_version=store.VERSION,project='demo',scenarios=choices)


@server.tool()
def demo_plan_scenario(scenario:presets.ScenarioName,expected_revision:str|None=None,source_revision:str|None=None)->dict:
    """Dry run station or reserve with C# reopening, measured diff and HMI checks. Inspect effects. Optional source_revision runs on a committed snapshot, with no apply_arguments for historical previews. Pass only the returned apply_arguments to demo_apply_scenario after reviewing the plan."""
    metadata,steps=scenario_steps(scenario)
    result=edit_demo('demo',steps,False,preview=True,expected=expected_revision,
                     include_diff=True,include_lint=True,scenario=metadata,source_revision=source_revision)
    return presets.preview(metadata,result)


@server.tool(annotations=READ_ONLY)
def demo_preview_screen(scenario:presets.ScenarioName,expected_revision:str|None=None,source_revision:str|None=None,
                        plan_id:str|None=None,expected_content_id:str|None=None)->dict:
    """Preview the single built-in scenario screen on an isolated Examples copy. Includes the measured plan, HMI findings, ordered geometry and directed bindings and commands. Supply both plan_id and expected_content_id to match demo_plan_scenario. No publish or runtime. IDs are local to the preview. source_sha256 belongs to the source snapshot only."""
    presets.check_pair(plan_id,expected_content_id)
    metadata,steps=scenario_steps(scenario)
    result=edit_demo('demo',steps,False,preview=True,expected=expected_revision,
                     include_diff=True,include_lint=True,scenario=metadata,source_revision=source_revision,
                     preview_window=True,plan_id=plan_id,expected_content_id=expected_content_id)
    return presets.inspection(metadata,result)


@server.tool()
def demo_apply_scenario(scenario:presets.ScenarioName,expected_revision:str,plan_id:str,expected_content_id:str)->dict:
    """Apply a previously reviewed fixed offline scenario to Examples. Requires matching revision, scenario-specific plan_id, measured content ID and no HMI errors. station sets the startup view and disables execution of stock Объект 1 in this copy."""
    presets.check_args(expected_revision,plan_id,expected_content_id)
    metadata,steps=scenario_steps(scenario)
    result=edit_demo('demo',steps,False,expected=expected_revision,plan_id=plan_id,
                     expected_content_id=expected_content_id,lint_policy='errors',scenario=metadata)
    return presets.applied(metadata,result)


@server.tool()
def demo_plan(steps:list[Step],expected_revision:str|None=None,include_diff:StrictBool=False,include_lint:StrictBool=False)->dict:
    """Dry run on a disposable Examples copy, reopen changes and report create/extend/disable_execution/unchanged. No publication. Use revision and plan_id for demo_apply. include_diff returns the measured semantic diff, first 25 rows and content_id. include_lint checks all resulting HMI screens and samples the first 25 findings."""
    return edit_demo('demo',steps,False,preview=True,expected=expected_revision,include_diff=include_diff,include_lint=include_lint)

@server.tool(annotations=READ_ONLY)
def demo_history(limit:StrictInt=10,offset:StrictInt=0,expected_revision:str|None=None)->dict:
    """Most recent committed revisions first. Includes parent, snapshot SHA-256 and operation names."""
    inv.page([],offset,limit)
    with editor_lock():
        return store.history(limit,offset,expected_revision)

@server.tool()
def demo_rollback(expected_revision:str,dry_run:StrictBool=True,expected_restore_sha256:str|None=None)->dict:
    """Preview restoring the parent revision. Pin expected_restore_sha256 to restore_sha256 from the preview. With dry_run=false commit a new, verified copy only if the chain is valid and has space. Previous revisions remain available."""
    return store.rollback(expected_revision,dry_run,expected_restore_sha256)

@server.tool()
def demo_compile(expected_revision:str|None=None)->dict:
    """Compile a temporary copy with local MasterSCADA in imitation mode. Check build artifacts then discard them. Never launches Runtime."""
    with editor_lock():
        rev,src,base=store.require_current(expected_revision)
        with store.stage_from(src,base['sha256']) as stage:
            res=invoke(stage.name,'compile',dict(steps=[]))
            folder=Path(res['FolderPath']).resolve()
            if not folder.is_relative_to(stage) or not res['compiled'] or not res['ImitationMode']:
                raise ToolError('Unexpected compile result')
            info=json.loads((folder/'cfg'/'ProjInfo.json').read_text(encoding='utf-8-sig'))
            version=str(info['VersionEditsInfo']['ProjectVersion'])
            limit=str(info['OptionsParametersInfo']['PLCConnectionsLimit'])
            size=(folder/'cfg'/'config.bin').stat().st_size
            js=(folder/'htdocs'/'generated'/'globalparams.js').read_text(encoding='utf8')
            if (info['ProjectName']!='Examples' or limit!='0' or size==0 or
                not (folder/'htdocs'/'index.html').is_file() or '"MainIP": "127.0.0.1"' not in js):
                raise ToolError('Unexpected generated configuration')
            return dict(revision=rev,version=version,compiled=True,has_warnings=res['HasWarnings'],
                        imitation_mode=True,plc_connections_limit=0,main_ip='127.0.0.1',config_bytes=size)

@server.tool()
def demo_create_object(name:str,parameters:list[Parameter]|None=None,project:Literal['demo']='demo',parent:list[str]|None=None)->dict:
    """Create/reuse an object under existing groups or objects. Parent is an array of names relative to Objects. Optional parameters use name, type and JSON value."""
    return edit_demo(project,[Step(op='object',parent=parent or [],name=name,parameters=parameters or [])])

@server.tool()
def demo_create_parameter(object_name:str,name:str,type:Types,value:StrictBool|StrictInt|StrictFloat,project:Literal['demo']='demo',parent:list[str]|None=None)->dict:
    """Append one parameter. Parent is the path to the object's parent, excluding object_name."""
    tag=Parameter(name=name,type=type,value=value)
    return edit_demo(project,[Step(op='parameter',parent=parent or [],name=object_name,parameters=[tag])])

@server.tool()
def demo_create_group(name:str,parent:list[str]|None=None,project:Literal['demo']='demo')->dict:
    """Create/reuse a GroupItem under the Objects root or a supported parent path."""
    return edit_demo(project,[Step(op='group',name=name,parent=parent or [])])

@server.tool()
def demo_link_parameters(source:list[str],target:list[str],project:Literal['demo']='demo')->dict:
    """Pass a value from source to target using ReadValue. Supply complete arrays of names relative to Objects ending with the parameter. No type conversion or replacement."""
    return edit_demo(project,[Step(op='link',source=source,target=target)])

@server.tool()
def demo_create_instance(name:str,template:LibraryType,parent:list[str]|None=None,project:Literal['demo']='demo')->dict:
    """Insert a BaseObjects library instance into the private Examples tree. parent is relative to Objects."""
    return edit_demo(project,[Step(op='instance',name=name,parent=parent or [],template=template)])

@server.tool()
def demo_create_screen(name:str,parent:list[str],elements:list[Graphic],width:StrictInt=1280,height:StrictInt=720,background:str='#FFFFFF',project:Literal['demo']='demo')->dict:
    """Create or extend a static object window. parent includes the owning object. Coordinates are pixels; use #RRGGBB or #AARRGGBB. Repeating a name requires identical properties."""
    return edit_demo(project,[Step(op='screen',name=name,parent=parent,elements=elements,width=width,height=height,background=background)])

@server.tool()
def demo_bind_graphics(name:str,parent:list[str],bindings:list[Binding],project:Literal['demo']='demo')->dict:
    """Bind object or library signals to window elements, one way. Use visible with BOOL, text with a text element, mode for Состояния/Режим. All paths from the Objects root."""
    return edit_demo(project,[Step(op='bind',name=name,parent=parent,bindings=bindings)])

@server.tool()
def demo_bind_commands(name:str,parent:list[str],commands:list[Command],project:Literal['demo']='demo')->dict:
    """Wire existing demo buttons to local pump or valve commands. Momentary Кнопка for commands, Кнопка с фиксацией only for РМУ. Offline editing only."""
    return edit_demo(project,[Step(op='commands',name=name,parent=parent,commands=commands)])

@server.tool()
def demo_apply(steps:list[Step],project:Literal['demo']='demo',expected_revision:str|None=None,plan_id:str|None=None,expected_content_id:str|None=None,lint_policy:Literal['off','errors','warnings']='off')->dict:
    """Apply 1–64 ordered group, object, instance, screen, bind, commands, startup, isolate_example (disables only stock Объект 1), parameter or link steps to a single staged copy. Publish only after reopening. For parameter steps name is the object name. All paths start below Objects. Optional expected_content_id enforces the measured demo_plan diff before publication. lint_policy='errors' rejects HMI errors, 'warnings' rejects both warnings and errors. Defaults to off."""
    return edit_demo(project,steps,False,expected=expected_revision,plan_id=plan_id,expected_content_id=expected_content_id,lint_policy=lint_policy)

@server.tool(annotations=READ_ONLY)
def demo_status()->dict:
    """Return the active Examples copy, revision and project version. Use project='demo' for fb_object and fb_summary."""
    with editor_lock():
        revision,folder,base=store.require_current(None)
        meta=ET.parse(folder/'info.xml')
        return dict(project='demo',revision=revision,folder=str(folder),sha256=base["sha256"],server_version=store.VERSION,
                    version=meta.findtext('ProjectVersion'),name=meta.findtext('ProjectName'))

if __package__:
    from . import demo_inventory as inv, demo_diff as delta, demo_lint as lint, demo_graph as graph, demo_check as design, demo_validate as validation
else:
    import demo_inventory as inv, demo_diff as delta, demo_lint as lint, demo_graph as graph, demo_check as design, demo_validate as validation

_cache=OrderedDict()
Kind=Literal['object','group','instance','parameter','screen','element']
EdgeKind=Literal['binding','command','read_value']


def snapshot_index(src,base,*,cache=True,diagnostic=False):
    # Caller holds editor_lock and already validated both snapshot files.
    key=(base['sha256'],diagnostic)
    if cache and key in _cache:
        _cache.move_to_end(key)
        data=_cache[key]
    else:
        with read_snapshot(src,base) as q:
            data=inv.inventory(q,diagnostic=diagnostic)
        if cache:
            _cache[key]=data
            while len(_cache)>4:
                _cache.popitem(last=False)
    return dict(revision=base['revision'],sha256=base['sha256'],version=base['version'],**data)


def index(expected):
    with editor_lock():
        return snapshot_index(*store.require_current(expected)[1:])


def header(data):
    return dict(project='demo',revision=data['revision'],sha256=data['sha256'],version=data['version'])


def graph_snapshot(revision,expected_revision,query,report_id):
    with editor_lock():
        rev=store.pointer() if revision is None else revision
        head,selected=store.snapshots([rev],expected_revision)
        src,base=selected[rev]
        token=delta.fingerprint([store.VERSION,head,rev,base['sha256'],query])
        if report_id is not None and token!=report_id:
            raise ToolError('Stale flow report or different query')
        data=snapshot_index(src,base)
    return graph.Graph(data),dict(schema_version=1,current=head,report_id=token,**header(data))


@server.tool(annotations=READ_ONLY)
def demo_validate_steps(steps:list[dict],revision:str|None=None,expected_revision:str|None=None,
                        offset:StrictInt=0,limit:StrictInt=25,report_id:str|None=None)->dict:
    """Static checks of 1..64 demo_plan step objects against a committed Examples snapshot. Returns errors, warnings and deferred library checks. No C# or changes. This does not replace demo_plan or grant an apply token. Pin expected_revision and report_id for subsequent pages."""
    inv.page([],offset,limit)
    validation.bounded(steps)
    query=['validate_steps',delta.fingerprint(steps)]
    g,meta=graph_snapshot(revision,expected_revision,query,report_id)
    summary,rows=validation.Validator(g).run(steps,lambda value:clean_step(Step.model_validate(value)))
    return dict(**meta,check='static',requires_plan=True,steps_sha256=query[1],summary=summary,
                **inv.page(rows,offset,limit))


@server.tool(annotations=READ_ONLY)
def demo_check_screen(scenario:presets.ScenarioName,revision:str|None=None,expected_revision:str|None=None,
                      section:Literal['all','screen','instances','elements','bindings','commands']='all',
                      include_matches:StrictBool=False,offset:StrictInt=0,limit:StrictInt=25,
                      report_id:str|None=None)->dict:
    """Compare a committed window with its pinned station or reserve design. Checks layout, templates, directed signal paths, properties, button behavior and startup when specified. Other windows are outside scope. Summary covers all sections, pages default to discrepancies. Pin expected_revision and report_id. No C# or Runtime."""
    inv.page([],offset,limit)
    spec,steps=presets.read_spec(lab.parent,scenario)
    query=['check_screen',scenario,spec['scenario_sha256'],section,include_matches]
    g,meta=graph_snapshot(revision,expected_revision,query,report_id)
    summary,all_rows=design.check(g,spec,steps)
    rows=[r for r in all_rows if (include_matches or r['status']!='match')
          and (section=='all' or r['section']==section)]
    return dict(**meta,scenario=scenario,scenario_sha256=spec['scenario_sha256'],screen=spec['screen'],
                section=section,include_matches=include_matches,summary=summary,**inv.page(rows,offset,limit))


@server.tool(annotations=READ_ONLY)
def demo_screen(item_id:StrictInt|None=None,path:list[str]|None=None,
                connected_only:StrictBool=False,revision:str|None=None,expected_revision:str|None=None,
                offset:StrictInt=0,limit:StrictInt=25,report_id:str|None=None)->dict:
    """Read one offline screen by ID OR exact name path. Includes layout in Z order, incoming display bindings and outgoing commands. Numbers and summary always refer to the entire screen, even with connected_only. Pin expected_revision and report_id when paging. No runtime states or actions."""
    graph.selector(item_id,path)
    inv.page([],offset,limit)
    g,meta=graph_snapshot(revision,expected_revision,['screen',item_id,path,connected_only],report_id)
    root=g.resolve(item_id,path,{'screen'})
    summary,order=g.screen(root,connected_only)
    page=inv.page(order,offset,limit)
    page['results']=[g.graphic(n,i) for n,i in page['results']]
    return dict(**meta,screen=g.items[root],summary=summary,connected_only=connected_only,**page)


@server.tool(annotations=READ_ONLY)
def demo_trace(item_id:StrictInt|None=None,path:list[str]|None=None,
               direction:Literal['incoming','outgoing','both']='both',max_depth:StrictInt=8,
               revision:str|None=None,expected_revision:str|None=None,offset:StrictInt=0,
               limit:StrictInt=25,report_id:str|None=None)->dict:
    """Trace recorded command, binding and ReadValue flows from one parameter or element. Provide item_id OR exact name path below Objects. Search both directions independently. UI elements are endpoints. Depth 1..32, route_ids always follow the value. No inferred equipment behavior."""
    graph.selector(item_id,path)
    inv.page([],offset,limit)
    if not 1<=max_depth<=32:raise ToolError('Use max_depth 1..32')
    g,meta=graph_snapshot(revision,expected_revision,['trace',item_id,path,direction,max_depth],report_id)
    root=g.resolve(item_id,path,{'parameter','element'})
    summary,order,found=g.trace(root,direction,max_depth)
    page=inv.page(order,offset,limit)
    page['results']=[dict(**g.describe(i),reached_via=found[i]) for i in page['results']]
    return dict(**meta,root=g.node(root),direction=direction,max_depth=max_depth,summary=summary,**page)


@server.tool(annotations=READ_ONLY)
def demo_equipment_io(item_id:StrictInt|None=None,path:list[str]|None=None,
                      section:Literal['connections','parameters']='connections',
                      revision:str|None=None,expected_revision:str|None=None,offset:StrictInt=0,
                      limit:StrictInt=25,report_id:str|None=None)->dict:
    """Map one offline library instance by ID OR exact path. Parameters include nested groups. Connections are direct recorded flows only. Each section has a separate report_id. No live values."""
    graph.selector(item_id,path)
    inv.page([],offset,limit)
    g,meta=graph_snapshot(revision,expected_revision,['equipment',item_id,path,section],report_id)
    root=g.resolve(item_id,path,{'instance'})
    summary,edges,params=g.equipment(root)
    records,describe=(edges,g.describe) if section=='connections' else (params,g.parameter)
    page=inv.page(records,offset,limit)
    page['results']=[describe(i) for i in page['results']]
    return dict(**meta,root=g.node(root),section=section,summary=summary,**page)


@server.tool(annotations=READ_ONLY)
def demo_lint(revision:str|None=None,screen_id:StrictInt|None=None,severity:Literal['all','error','warning']='all',
              offset:StrictInt=0,limit:StrictInt=25,expected_revision:str|None=None,report_id:str|None=None)->dict:
    """Read-only checks of Examples HMI layout, startup, commands, bindings and conflicts. Defaults to current revision. Global startup issues are included with every screen. Summary precedes severity filtering."""
    inv.page([],offset,limit)
    with editor_lock():
        selected_rev=store.pointer() if revision is None else revision
        head,selected=store.snapshots([selected_rev],expected_revision)
        src,base=selected[selected_rev]
        token=delta.fingerprint([store.VERSION,head,selected_rev,base['sha256'],screen_id,severity])
        if report_id is not None and report_id!=token:
            raise ToolError('Stale lint report or different filters')
        data=snapshot_index(src,base,diagnostic=True)
    result=lint.analyze(data,screen_id)
    selected_issues=[i for i in result['issues'] if severity=='all' or i['severity']==severity]
    return dict(**header(data),schema_version=1,current=head,report_id=token,screen_id=screen_id,
                summary=result['summary'],**inv.page(selected_issues,offset,limit))


@server.tool(annotations=READ_ONLY)
def demo_revision(revision:str,section:Literal['overview','items','connections']='overview',
                  offset:StrictInt=0,limit:StrictInt=25,expected_revision:str|None=None)->dict:
    """Read a committed Examples revision without restoring it. Pass an exact ID from demo_history. expected_revision pins the active head."""
    inv.page([],offset,limit)
    if section=='overview' and offset:
        raise ToolError('Overview has no offset')
    with editor_lock():
        head,selected=store.snapshots([revision],expected_revision)
        data=snapshot_index(*selected[revision])
    body=data['summary'] if section=='overview' else inv.page(data[section],offset,limit)
    return dict(**header(data),current=head,section=section,**body)


@server.tool(annotations=READ_ONLY)
def demo_diff(before:str,after:str,section:Literal['all','items','connections']='all',
              action:Literal['all','added','removed','modified']='all',prefix:list[str]|None=None,
              offset:StrictInt=0,limit:StrictInt=25,expected_revision:str|None=None,comparison_id:str|None=None)->dict:
    """Compare two exact IDs in committed history by path and directed endpoints. summary covers the full diff. Filtered requests also return filters and selected_summary with counts and a digest over all matching rows. Pin current head and comparison_id when paging."""
    inv.page([],offset,limit)
    with editor_lock():
        head,selected=store.snapshots([before,after],expected_revision)
        token=delta.fingerprint([store.VERSION,head,before,selected[before][1]['sha256'],
                                 after,selected[after][1]['sha256'],section,action,prefix or []])
        if comparison_id is not None and comparison_id!=token:
            raise ToolError('Stale comparison or different filters')
        left=snapshot_index(*selected[before])
        right=snapshot_index(*selected[after])
    changes=delta.compare(left,right)
    rows=list(delta.select(changes,section,action,prefix or []))
    extra={}
    if section!='all' or action!='all' or prefix:
        extra=dict(filters=dict(section=section,action=action,prefix=prefix or []),
                   selected_summary=delta.summarize(rows))
    return dict(schema_version=1,current=head,comparison_id=token,before=header(left),after=header(right),
                summary=delta.summarize(changes),**extra,**inv.page(rows,offset,limit))


def inventory_source(revision,expected_revision):
    if revision is None:
        data=index(expected_revision)
        return data,header(data)
    with editor_lock():
        head,selected=store.snapshots([revision],expected_revision)
        data=snapshot_index(*selected[revision])
    return data,dict(**header(data),current=head)


@server.tool(annotations=READ_ONLY)
def demo_overview(expected_revision:str|None=None,revision:str|None=None)->dict:
    """Read-only Examples inventory under Objects. Counts semantic items, data types and logical connections, not internal storage nodes. Optional revision selects a committed snapshot. expected_revision pins the active head."""
    data,meta=inventory_source(revision,expected_revision)
    return dict(**meta,**data['summary'])


@server.tool(annotations=READ_ONLY)
def demo_find(query:str='',kind:Kind|None=None,prefix:list[str]|None=None,offset:StrictInt=0,limit:StrictInt=25,
              expected_revision:str|None=None,revision:str|None=None)->dict:
    """Search offline Examples by ID, path, caption, type or template. Case-insensitive, ё=е. Prefix is a list of names below Objects. Page size 1..100. revision selects history, expected_revision guards the head."""
    data,meta=inventory_source(revision,expected_revision)
    hits=list(inv.search(data,query,kind,prefix or []))
    return dict(**meta,**inv.page(hits,offset,limit))


def incident(e,item_id,direction):
    if item_id is None:return True
    return ((direction!='incoming' and item_id==e['source']['id']) or
            (direction!='outgoing' and item_id==e['target']['id']))


@server.tool(annotations=READ_ONLY)
def demo_inspect(item_id:StrictInt,expected_revision:str|None=None,revision:str|None=None)->dict:
    """Read an inventory item's details and the number of direct children, incoming and outgoing value flows. Use the same revision as demo_find. expected_revision guards the head."""
    data,meta=inventory_source(revision,expected_revision)
    item=next((r for r in data['items'] if r['id']==item_id),None)
    if item is None:raise ToolError('Unknown semantic item ID')
    return dict(**meta,item=item,children=sum(r['parent_id']==item_id for r in data['items']),
                incoming=sum(incident(e,item_id,'incoming') for e in data['connections']),
                outgoing=sum(incident(e,item_id,'outgoing') for e in data['connections']))


@server.tool(annotations=READ_ONLY)
def demo_connections(item_id:StrictInt|None=None,kind:EdgeKind|None=None,
                     direction:Literal['incoming','outgoing','both']='both',offset:StrictInt=0,limit:StrictInt=25,
                     expected_revision:str|None=None,revision:str|None=None,
                     source_prefix:list[str]|None=None,target_prefix:list[str]|None=None)->dict:
    """Read actual value flow, from provider to consumer. Use an element or parameter ID to filter by endpoint. Prefixes match path components below Objects (case-insensitive). revision selects history, expected_revision guards the head."""
    data,meta=inventory_source(revision,expected_revision)
    if direction!='both' and item_id is None:raise ToolError('Direction requires an item ID')
    if item_id is not None and not any(r['id']==item_id for r in data['items']):raise ToolError('Unknown semantic item ID')
    def normalized(prefix):
        if prefix and (len(prefix)>36 or any(not part.strip() or len(part)>256 for part in prefix)):
            raise ToolError('Use up to 36 nonempty prefix components of at most 256 characters')
        return list(map(inv.fold,prefix or []))
    src,dst=normalized(source_prefix),normalized(target_prefix)
    def matches(endpoint,prefix):
        return not prefix or list(map(inv.fold,endpoint['path'][:len(prefix)]))==prefix
    rows=[r for r in data['connections'] if (not kind or r['kind']==kind) and incident(r,item_id,direction)
          and matches(r['source'],src) and matches(r['target'],dst)]
    return dict(**meta,**inv.page(rows,offset,limit))


@server.tool(annotations=READ_ONLY)
def demo_export(section:Literal['items','connections'],expected_revision:str,offset:StrictInt=0,limit:StrictInt=50,
                revision:str|None=None)->dict:
    """Export deterministic JSON pages from a pinned revision. Use demo_status.revision for expected_revision (active head), optional revision for history. No server-side output path."""
    data,meta=inventory_source(revision,expected_revision)
    return dict(**meta,schema_version=1,section=section,**inv.page(data[section],offset,limit))

if __name__=="__main__":
    server.run()
