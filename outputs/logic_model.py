"""Offline ST definitions and direct ReadValue links. All edits are typed and bounded."""
from typing import Literal
from pydantic import StrictInt,StrictBool,Field
from copy import deepcopy
from collections import defaultdict
import re
if __package__:from . import native_program as n
else:import native_program as n
if __package__:from . import logic_existing as existing
else:import logic_existing as existing
st=n.st
check=n.check
class Edit(st.Model):
    token:StrictInt|None=Field(None,ge=1,le=1600)
    expected:str|None=Field(None,min_length=1,max_length=40)
    op:Literal['nest_block','edit_token','copy_block','edit_body','use_block','connect','disconnect']
    target:StrictInt=Field(gt=0)
    source:StrictInt|None=Field(None,gt=0)
    name:str|None=Field(None,max_length=40)
    body:str|None=Field(None,min_length=1,max_length=8192)

class Frame(st.Model):
    scan:StrictInt=Field(ge=25,le=380)
    inputs:dict[str,StrictBool]=Field(min_length=1,max_length=12)
    expect:dict[str,StrictBool]=Field(min_length=1,max_length=12)

def shape(unit):
    return [(p['name'],p['access'],p['type']) for p in unit['pins']]

def variable(p):
    typ=p['type'];value=p['initial']
    if p['access'] not in ('Input','Output'):raise ValueError('Unsupported port direction')
    if value is None:raise ValueError('Missing or unsupported scalar initial value')
    if typ=='BOOL' and value in ('True','False'):value=value=='True'
    elif typ in ('INT','DINT'):value=int(value)
    elif typ=='REAL':value=float(value.replace(',','.'))
    else:raise ValueError('Unsupported scalar type')
    return st.Variable(name=p['name'],type=typ,direction=p['access'].lower(),initial=value)

def unit_model(u):
    if u['body'] is None:raise ValueError('ST text absent, protected or outside supported subset')
    return st.Unit(name=u['name'],variables=[variable(p) for p in u['pins']],body=u['body'],
                   blocks=[st.Instance(name=b['name'],type=b['type']) for b in u['instances']])

def definition(unit,units=None):
    if unit['kind']!='FunctionBlockST' or any(p['providers'] for p in unit['pins']) or existing.extended(unit):
        raise ValueError('Expected local scalar ST FB without masked comments or hidden state')
    return st.normalise(program(unit,units or {}))['body']

def program(u,units):
    defs={};visiting=set()
    def visit(parent):
        if parent['id'] in visiting:raise ValueError('Recursive FB declaration')
        if len(visiting)>4:raise ValueError('Nested depth limit')
        visiting.add(parent['id'])
        for b in parent['instances']:
            if b['custom']:
                origin=units.get(b['template'])
                if not origin:raise ValueError('Include referenced FB '+str(b['template']))
                if origin['name']!=b['type'] or origin['kind']!='FunctionBlockST':raise ValueError('Declaration type mismatch')
                if existing.extended(origin) or any(p['providers'] for p in origin['pins']):raise ValueError('Nested replay requires local scalar types')
                if origin['id'] not in defs:
                    visit(origin)
                    defs[origin['id']]=unit_model(origin)
            elif b['type'] not in st.STANDARD:raise ValueError('External FB not supported')
        visiting.remove(parent['id'])
    visit(u)
    spec=st.Program(owner='LogicBenchLocal',definitions=list(defs.values()),**unit_model(u).model_dump())
    st.normalise(spec)
    return spec

def index(data):
    units={u['id']:u for u in data['units']}
    pins={p['id']:(u,p) for u in units.values() for p in u['pins']}
    decl={b['id']:(u,b) for u in units.values() for b in u['instances']}
    return units,pins,decl

def cycle(graph):
    seen=set()
    def walk(v,path):
        if v in path:return path[path.index(v):]+[v]
        if v in seen:return []
        seen.add(v)
        for w in sorted(graph.get(v,())):
            found=walk(w,path+[v])
            if found:return found
        return []
    for k in sorted(graph):
        path=walk(k,[])
        if path:return path
    return []

class Draft(st.Model):
    unit_id:StrictInt=Field(gt=0)
    body:str=Field(min_length=1,max_length=8192)

def tokens(body):
    return [match for match in st.TOKEN.finditer(body) if not match[0].isspace() and not match[0].startswith(('(*','//'))]

def location(body,text):
    tok=re.search(r', token (\d+) near ',text)
    pos=re.search(r'character (\d+)',text)
    if tok:
        spans=tokens(body)
        idx=int(tok[1])-1
        offset=spans[idx].start() if 0<=idx<len(spans) else len(body)
    elif pos:offset=int(pos[1])-1
    else:return {}
    return dict(line=1+body.count('\n',0,offset),column=offset-body.rfind('\n',0,offset))

def definite(body):
    # Only run after the restricted parser accepts the whole unit.
    # Intersect the writes on all exits of each IF. FB named arguments
    # are nested in parentheses and are not assignments to the caller.
    words=[x[0] for x in tokens(body)]
    writes=set();stack=[];level=0
    for i,w in enumerate(words):
        if w=='(':level+=1
        if w==')':level-=1
        if level:continue
        kw=w.upper()
        if kw=='IF':
            stack.append((writes,[],False));writes=set()
        elif kw in ('ELSIF','ELSE'):
            previous,branches,_=stack[-1]
            branches.append(writes);writes=set()
            stack[-1]=previous,branches,kw=='ELSE'
        elif kw=='END_IF':
            previous,branches,other=stack.pop()
            writes=previous|(writes.intersection(*branches) if other else set())
        elif words[i+1:i+2]==[':=']:writes.add(w)
    return writes

def diagnose(data,diagrams=()):
    units,pins,decl=index(data)
    issues=[];links=[];adj=defaultdict(set)
    def issue(code,unit,detail,level='error',**kw):
        issues.append(dict(code=code,unit=unit,detail=detail,level=level,**kw))
    nested={k:[b['template'] for b in u['instances'] if b['custom']] for k,u in units.items()}
    recursion=cycle(nested)
    if recursion:issue('FB_RECURSION',recursion[0],'Recursive declaration chain',path=recursion)
    profiles=[]
    for k,u in units.items():
        if u['kind'] in ('ProgramST','FunctionBlockST'):
            if u['body'] is None:
                issue('ST_UNAVAILABLE',k,'Source not inspected. Unsupported syntax, literal, comment or size.','warning')
            elif any(b['custom'] and b['template'] not in units for b in u['instances']):
                issue('FB_NOT_SELECTED',k,'Include referenced project FB in unit_ids','warning')
            else:
                try:
                    if existing.extended(u):
                        detail=existing.analyse(u,units)
                        profiles.append(dict(unit=k,**detail))
                        if detail['external_signatures']:issue('EXTERNAL_SIGNATURE',k,'Known arguments only, external behaviour not checked','warning')
                    elif u['kind']=='ProgramST':program(u,units)
                    else:definition(u,units)
                except (ValueError,KeyError,RecursionError) as exc:
                    text=str(exc).splitlines()[0][:210]
                    codes={'Bit index':'BIT_RANGE','Unknown system':'FIELD_NAME','Input is read-only':'ST_INPUT_WRITE','Assign every':'ST_UNASSIGNED',
                           'Only positive literal':'ST_DIVISOR','Unknown local':'ST_OPERAND','Expected BOOL':'ST_TYPE',
                           'Expected numeric':'ST_TYPE','Incompatible comparison':'ST_TYPE','Unused FB':'ST_UNUSED_INSTANCE'}
                    code=next((value for key,value in codes.items() if text.startswith(key)),'ST_SUBSET')
                    issue(code,k,text,**location(u['body'],text))
                else:
                    assigned=definite(u['body'])
                    for p in u['pins']:
                        if p['access']=='Output' and p['name'] not in assigned:
                            issue('ST_RETAIN_PATH',k,'Some paths retain previous value of '+p['name'],'warning',pin=p['id'])
                        if p['access']=='Input' and not re.search(r'(?<!\w)'+re.escape(p['name'].replace(' ','_'))+r'(?!\w)',u['body']):
                            issue('UNUSED_INPUT',k,p['name'],'warning',pin=p['id'])
        for p in u['pins']:
            if len(p['providers'])>1:issue('MULTIPLE_SOURCES',k,'Multiple providers',pin=p['id'])
            for src in p['providers']:
                if src['unit'] is None:continue
                links.append(dict(source_program=src['unit'],source=src['id'],target_program=k,target=p['id'],type=p['type']))
                if src['id'] not in pins:issue('LINK_OUTSIDE',k,'Include upstream program '+str(src['unit']),'warning',pin=p['id'])
                elif pins[src['id']][1]['access']!='Output' or p['access']!='Input':issue('DIRECTION',k,'Expected output to input',pin=p['id'])
                if p['type']!=src['type']:issue('LINK_TYPE',k,'Different scalar types',pin=p['id'])
                adj[src['unit']].add(k)
    loop=cycle(adj)
    if loop:issue('PROGRAM_CYCLE',loop[0],'Direct ReadValue dependency loop',path=loop)
    for d in diagrams:
        k=d['id']
        if d['language']=='LAD':
            def line(x,top):
                parts=x.get('children') or []
                if not parts:issue('EMPTY_LINE',k,'Empty ladder line','warning',node=x['id'])
                for p in parts:
                    if p['kind'].endswith(('.Coil','.Contact')) and p['reference']==None:issue('MISSING_REFERENCE',k,'Unbound device',node=p['id'])
                    if p['kind'].endswith('.PowerBranch'):
                        if len(p['children'])<2:issue('INVALID_BRANCH',k,'Branch has fewer than two arms',node=p['id'])
                        for child in p['children']:line(child,False)
                if top and parts and all(p['kind'].endswith(('.Contact','.PowerBranch')) for p in parts):
                    issue('NO_COIL',k,'No output coil on contact line','warning',node=x['id'])
            for x in d['nodes']:line(x,True)
            continue
        graph=defaultdict(set);targets=set();used=set()
        owner={p['port']['id']:x['id'] for x in d['nodes'] for p in x['ports'] or []}
        for e in d['edges']:
            a,b=e['source'],e['target']
            if not a or not b:
                issue('MISSING_ENDPOINT',k,'Unresolved wire',wire=e['id']);continue
            if b['id'] in targets:issue('MULTIPLE_DRIVERS',k,'Repeated destination',wire=e['id'])
            targets.add(b['id']);used.add(a['id'])
            if a['id'] in owner and b['id'] in owner:graph[owner[a['id']]].add(owner[b['id']])
            if {a['type'],b['type']} & {'INT','DINT','REAL','LINT','LREAL'} and 'BOOL' in (a['type'],b['type']):
                issue('WIRE_TYPE',k,'Check implicit BOOL conversion','warning',wire=e['id'])
        for x in d['nodes']:
            if x['ports'] and not any(p['port']['id'] in used for p in x['ports']):
                issue('NO_CONSUMER',k,'No outgoing wire. Check for side effects.','warning',node=x['id'])
        if len(graph)<=256:
            path=cycle(graph)
            if path:issue('FBD_FEEDBACK',k,'Review feedback and scan order','warning',path=path)
        else:issue('GRAPH_LIMIT',k,'Cycle check omitted above 256 nodes','warning')
    return dict(diagnostics=issues,errors=sum(x['level']=='error' for x in issues),warnings=sum(x['level']=='warning' for x in issues),
                links=links,profiles=profiles,compiled=False,scope='selected units, supported ST subset, direct ReadValue and diagram structure')
