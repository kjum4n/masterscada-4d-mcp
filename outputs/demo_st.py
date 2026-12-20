"""Local Structured Text subset, typed declarations and model validation.
Only local expressions, named instances, assignments and IF are emitted.
"""
from __future__ import annotations
import re, math, struct
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictFloat, StrictInt

Scalar=StrictBool|StrictInt|StrictFloat
class Model(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True,allow_inf_nan=False)
class Variable(Model):
    name:str
    type:Literal['BOOL','INT','DINT','REAL']
    direction:Literal['input','output','local']
    initial:Scalar|None=None
class Instance(Model):
    name:str
    type:str
class Unit(Model):
    name:str
    variables:list[Variable]=Field(min_length=1,max_length=48)
    blocks:list[Instance]=Field(default_factory=list,max_length=16)
    body:str=Field(min_length=1,max_length=8192)
class Program(Unit):
    owner:str
    definitions:list[Unit]=Field(default_factory=list,max_length=4)
class Frame(Model):
    scan:StrictInt=Field(ge=25,le=400)
    inputs:dict[str,Scalar]=Field(default_factory=dict,max_length=24)
    expect:dict[str,Scalar]=Field(default_factory=dict,max_length=24)

class TransitionWindow(Model):
    signal:str=Field(min_length=1,max_length=96)
    start:StrictInt=Field(ge=25,le=399)
    earliest:StrictInt=Field(ge=26,le=400)
    latest:StrictInt=Field(ge=26,le=400)
    end:StrictInt=Field(ge=26,le=400)
    to:StrictBool

def ports(ins,outs):
    return dict(inputs=ins,outputs=outs)
STANDARD={
    **{k:ports({'IN':'BOOL','PT':'TIME'},{'Q':'BOOL','ET':'TIME'}) for k in ('TON','TOF','TP')},
    **{k:ports({'CLK':'BOOL'},{'Q':'BOOL'}) for k in ('R_TRIG','F_TRIG')},
    'SR':ports({'S1':'BOOL','R':'BOOL'},{'Q1':'BOOL'}),
    'RS':ports({'S':'BOOL','R1':'BOOL'},{'Q1':'BOOL'}),
    'CTU':ports({'CU':'BOOL','R':'BOOL','PV':'INT'},{'Q':'BOOL','CV':'INT'}),
    'CTD':ports({'CD':'BOOL','LD':'BOOL','PV':'INT'},{'Q':'BOOL','CV':'INT'}),
}
WORDS=set('IF THEN ELSE ELSIF END_IF TRUE FALSE AND OR NOT XOR MOD VAR VAR_INPUT VAR_OUTPUT VAR_GLOBAL VAR_EXTERNAL END_VAR FOR WHILE REPEAT UNTIL DO END_FOR END_WHILE END_REPEAT CASE END_CASE OF EXIT RETURN END_PROGRAM FUNCTION FUNCTION_BLOCK PROGRAM END_FUNCTION_BLOCK END_FUNCTION BYTE WORD DWORD LWORD SINT USINT UINT UDINT LINT ULINT LREAL DATE DT TIME_OF_DAY TOD DATE_AND_TIME WSTRING INT DINT REAL BOOL TIME EN ENO IN OUT IN_OUT AT RETAIN CONSTANT STRUCT END_STRUCT CONFIGURATION TASK ACTION STEP TRANSITION STRING ARRAY TYPE POINTER TO BY RESOURCE REF ADR NULL THIS SUPER SCANNO RESOURCES OBJECTROOT SYSTEMROOT'.split())|set(STANDARD)
ID=r'[A-Za-zА-Яа-яЁё][A-Za-zА-Яа-яЁё_0-9]{0,39}'
TOKEN=re.compile(r'\s+|\(\*.*?\*\)|//[^\n]*|T#[0-9]{1,7}(?:ms|s)|'+ID+r'|[0-9]+(?:\.[0-9]+)?|:=|<>|<=|>=|[=><()+*/;.,-]',re.DOTALL|re.I)
def identifier(name):
    if not re.fullmatch(ID,name) or name.upper() in WORDS:
        raise ValueError('Invalid or reserved ST identifier: '+name[:64])
    return name

def number(typ,v):
    if v is None:v=False if typ=='BOOL' else 0
    if typ=='BOOL' and type(v)==bool:return v
    if typ in ('INT','DINT') and type(v)==int:
        bound=2**(15 if typ=='INT' else 31)
        if -bound<=v<bound:return v
    if typ=='REAL' and type(v) in (int,float) and abs(v)<=3.40282346e38:
        f=struct.unpack('f',struct.pack('f',v))[0]
        if f or not v:return f
    raise ValueError('Invalid '+typ+' value')

def literal(v):
    if isinstance(v,bool):return str(v).upper()
    if isinstance(v,float):
        s=format(v,'.9g')
        return s if 'e' in s or '.' in s else s+'.0'
    return str(v)

class Parser:
    """Recognise the closed subset. Reconstruct tokens instead of forwarding source."""
    def __init__(self,unit,library):
        self.vars={v.name:v for v in unit.variables}
        self.fb={b.name:library[b.type] for b in unit.blocks}
        self.ts=[]
        i=0
        while i<len(unit.body):
            m=TOKEN.match(unit.body,i)
            if not m:raise ValueError('Invalid ST token at character '+str(i+1))
            t=m.group()
            i=m.end()
            if t.isspace() or t.startswith(('(*','//')):continue
            self.ts.append(t.upper() if t.upper() in WORDS else t)
        if len(self.ts)>1600:raise ValueError('ST token limit')
        self.pos=0
        self.used=set()
        self.assigned=set()
    def peek(self):
        return self.ts[self.pos] if self.pos<len(self.ts) else ''
    def error(self,msg):
        raise ValueError(f'{msg}, token {self.pos+1} near {self.peek()[:40]!r}')
    def take(self,t=None):
        v=self.peek()
        if not v or (t is not None and v!=t):self.error('Expected '+str(t or 'expression'))
        self.pos+=1
        return v
    precedence={'OR':1,'XOR':2,'AND':3,'=':4,'<>':4,'<':5,'>':5,'<=':5,'>=':5,
                '+':6,'-':6,'*':7,'/':7,'MOD':7}
    numeric=('INT','DINT','REAL')
    def require(self,expected,actual):
        if expected==actual:return
        if expected in self.numeric and actual in self.numeric:
            if expected=='REAL' or actual!='REAL':return
        self.error(f'Expected {expected}, got {actual}')
    def read_variable(self):
        return self.vars[self.take()].type
    def expr(self,level=0,minimum=1):
        if level>24:self.error('Expression depth limit')
        unary=[]
        while self.peek() in ('NOT','+','-'):
            unary.append(self.take())
            if len(unary)>8:self.error('Unary expression depth limit')
        v=self.peek()
        if v=='(':
            self.take();typ=self.expr(level+1);self.take(')')
        elif v in self.vars:
            typ=self.read_variable()
        elif v in ('TRUE','FALSE'):
            self.take();typ='BOOL'
        elif re.fullmatch(r'[0-9]{1,10}(?:\.[0-9]{1,9})?',v):
            self.take()
            typ='REAL' if '.' in v else 'DINT'
            if typ=='DINT' and int(v)>2147483647+int(unary[-1:]==['-']):self.error('Integer literal out of range')
        elif v in self.fb:
            self.take();self.take('.')
            if self.peek() not in self.fb[v]['outputs']:self.error('Not a declared FB output')
            typ=self.fb[v]['outputs'][self.take()]
        else:self.error('Unknown local operand')
        for op in reversed(unary):
            if op=='NOT':self.require('BOOL',typ)
            elif typ not in self.numeric:self.error('Expected numeric operand')
        while self.precedence.get(self.peek(),0)>=minimum:
            op=self.take()
            if op in ('/','MOD') and (not self.peek().isdigit() or int(self.peek())==0):
                self.error('Only positive literal divisors supported')
            right=self.expr(level+1,self.precedence[op]+1)
            numeric=typ in self.numeric and right in self.numeric
            if op in ('AND','OR','XOR'):
                self.require('BOOL',typ);self.require('BOOL',right)
            elif op in ('=','<>','<','>','<=','>='):
                if not numeric and typ!=right:self.error('Incompatible comparison operands')
                typ='BOOL'
            else:
                if not numeric:self.error('Arithmetic requires numbers')
                if 'REAL' in (typ,right):
                    if op=='MOD':self.error('MOD requires integers')
                    typ='REAL'
                else:typ='DINT'
        return typ
    def statements(self,depth=0):
        if depth>8:self.error('IF nesting limit')
        start=self.pos
        while self.peek() not in ('','ELSE','ELSIF','END_IF'):
            key=self.peek()
            if key=='IF':
                self.take();self.require('BOOL',self.expr());self.take('THEN');self.statements(depth+1)
                while self.peek()=='ELSIF':
                    self.take();self.require('BOOL',self.expr());self.take('THEN');self.statements(depth+1)
                if self.peek()=='ELSE':
                    self.take();self.statements(depth+1)
                self.take('END_IF')
            elif key in self.vars:
                if self.vars[key].direction=='input':self.error('Input is read-only')
                self.assigned.add(key)
                self.take();self.take(':=');self.require(self.vars[key].type,self.expr())
            elif key in self.fb:
                if key in self.used:self.error('Only one call per instance per scan')
                self.used.add(key)
                self.take();self.take('(')
                left=dict(self.fb[key]['inputs'])
                while left:
                    arg=self.peek()
                    if arg not in left:self.error('Expected a named input: '+','.join(left))
                    self.take();self.take(':=')
                    expected=left.pop(arg)
                    if expected=='TIME':
                        m=re.fullmatch(r'(?i)T#([0-9]{1,7})(ms|s)',self.peek())
                        if not m or not 1<=int(m[1])*(1 if m[2].lower()=='ms' else 1000)<=600000:
                            self.error('PT must be T#1ms through T#600s')
                        self.take()
                    else:self.require(expected,self.expr())
                    if left:self.take(',')
                self.take(')')
            else:self.error('Expected a local assignment, declared FB call or IF')
            self.take(';')
        if self.pos==start:self.error('Empty statement list')
    def parse(self):
        self.statements()
        if self.peek():self.error('Unexpected statement')
        if self.used!=set(self.fb):self.error('Unused FB instance')
        if any(x.direction=='output' and x.name not in self.assigned for x in self.vars.values()):
            self.error('Assign every declared output')
        return ' '.join(self.ts).replace(' . ','.').replace(' ; ',';\n').replace(' ;',';').replace(' ,',',').replace('( ','(').replace(' )',')')

def normalise(spec):
    identifier(spec.owner)
    lib=dict(STANDARD)
    costs={k:1 for k in STANDARD}
    seen={spec.owner.upper()}
    def convert(u):
        identifier(u.name)
        if u.name.upper() in seen:raise ValueError('Duplicate program or FB type '+u.name)
        seen.add(u.name.upper())
        names=set(seen)
        for v in [*u.variables,*u.blocks]:
            if identifier(v.name).upper() in names:raise ValueError('Duplicate ST name '+v.name)
            names.add(v.name.upper())
        if not any(v.direction=='output' for v in u.variables):raise ValueError('Declare an output')
        for b in u.blocks:
            if b.type not in lib:raise ValueError('Unknown or recursive FB type '+b.type[:48])
        costs[u.name]=1+sum(costs[b.type] for b in u.blocks)
        if costs[u.name]>129:raise ValueError('Maximum 128 nested instances after expansion')
        unit=dict(name=u.name,variables=[dict(name=v.name,type=v.type,direction=v.direction,initial=str(number(v.type,v.initial))) for v in u.variables],
                  blocks=[b.model_dump() for b in u.blocks],body=Parser(u,lib).parse())
        lib[u.name]=ports(*({v.name:v.type for v in u.variables if v.direction==d} for d in ('input','output')))
        return unit
    defs=[convert(u) for u in spec.definitions]
    return dict(**convert(spec),definitions=defs)

def requests(spec,frames=None):
    unit=normalise(spec)
    if frames is not None:
        if not 1<=len(frames)<=64 or any(a.scan>=b.scan for a,b in zip(frames,frames[1:])):
            raise ValueError('Use 1..64 frames with strictly increasing scan numbers')
        pins={v['name']:v for v in unit['variables']}
        code=['ScanNo := ScanNo + 1;']
        count=0
        for f in frames:
            if not f.inputs and not f.expect:raise ValueError('Empty frame')
            for fields,direction in [(f.inputs,'input'),(f.expect,'output')]:
                for name,val in fields.items():
                    if name not in pins or pins[name]['direction']!=direction:raise ValueError('Expected '+direction+' '+name[:44])
                    lit=literal(number(pins[name]['type'],val))
                    if direction=='input':code.append(f'IF ScanNo = {f.scan} THEN {name} := {lit}; END_IF;')
                    else:count+=1
        if not 1<=count<=256:raise ValueError('Provide 1..256 expected values')
        for v in unit['variables']:
            if v['direction']=='input':v['direction']='local'
        unit['variables'].append(dict(name='ScanNo',type='INT',direction='output',initial='0'))
        unit['body']='\n'.join(code+[unit['body']])
    attrs=[dict(name=v['name'],type=v['type'],value=v['initial']) for v in unit['variables'] if v['direction']!='local']
    if sum(len(x['body']) for x in [unit]+unit['definitions'])>24576:raise ValueError('Combined ST too large')
    return [dict(op='object',parent=[],name=spec.owner,parameters=attrs),dict(op='structured',parent=[spec.owner],unit=unit)]
import hashlib,json,os
from pathlib import Path
from contextlib import ExitStack
from mcp.server.mcpserver.exceptions import ToolError

def digest(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,allow_nan=False).encode()).hexdigest()

def catalog():
    data=json.loads((Path(__file__).resolve().parents[1]/'work/dev8/st_example.json').read_bytes())
    requests(Program.model_validate(data['spec']),[Frame.model_validate(f) for f in data['frames']])
    return dict(standard=STANDARD,types=['BOOL','INT','DINT','REAL'],directions=['input','output','local'],
                syntax='Assignments, IF/ELSIF/ELSE/END_IF, named FB calls once per instance, instance.output, PT=T#1ms..T#600s. Use exact identifier case. No global access or loops.',
                limits=dict(variables_per_unit=48,blocks_per_unit=16,definitions=4,expanded_instances=128,frames=64,scan=[25,400],checks=256),
                local='Unlinked POU parameter with output access',example=data)

def registry(rows,rev):
    result={}
    while rev!='baseline':
        row=rows[rev]
        if 'st_spec' in row:
            spec=Program.model_validate(row['st_spec'])
            if digest(requests(spec))!=row.get('content_id') or spec.owner.upper() in result:
                raise ToolError('Invalid ST revision metadata')
            result[spec.owner.upper()]=spec
        rev=row.get('restored_from',row['parent'])
    return result

def evaluate(spec,frames,rows):
    types={v.name:v.type for v in spec.variables if v.direction=='output'}
    samples={r['ScanNo']:r for r in rows if type(r.get('ScanNo')) is int}
    checks=[]
    for f in frames:
        for key,value in f.expect.items():
            actual=samples.get(f.scan,{}).get(key)
            expected=number(types[key],value)
            if types[key]=='REAL':
                ok=type(actual) in (int,float) and math.isclose(actual,expected,rel_tol=1e-6,abs_tol=1e-7)
            else:ok=type(actual) is type(expected) and actual==expected
            checks.append(dict(scan=f.scan,signal=key,expected=expected,actual=actual,passed=ok))
    missing=[f.scan for f in frames if f.expect and f.scan not in samples]
    return dict(passed=bool(checks) and all(c['passed'] for c in checks),checks=checks,
                passed_count=sum(c['passed'] for c in checks),missing_scans=missing,
                observed_scans=len(samples),last_scan=max(samples,default=None))

def build(store,stage):
    result=store.invoke(stage.name,'compile',dict(steps=[]))
    folder=Path(result['FolderPath']).resolve()
    if (not folder.is_relative_to(stage) or not result['compiled'] or not result['ImitationMode']
        or result['HasWarnings'] or not (folder/'cfg/config.bin').stat().st_size):
        raise ToolError('Expected a clean imitation build')
    info=json.loads((folder/'cfg/ProjInfo.json').read_bytes())
    if (info['ProjectName']!='Examples' or info['ProjectId']!=store.DEMO_GUID or
        str(info['OptionsParametersInfo']['PLCConnectionsLimit'])!='0'):
        raise ToolError('Unexpected controller configuration')
    return folder

def operation(store,action,expected,**kwargs):
    # MCP hides unhandled exceptions. Keep validation diagnostics visible to the caller.
    try:return _operation(store,action,expected,**kwargs)
    except ValueError as exc:raise ToolError('ST validation: '+str(exc)[:300]) from exc

def _operation(store,action,expected,*,spec=None,owner=None,plan_id=None,frames=None):
    if action=='test' and not frames:raise ToolError('Supply at least one test frame')
    if action=='test' and os.environ.get('MS4D_TRUSTED_TEST_HOST')!='1':
        raise ToolError('Runtime disabled. Set MS4D_TRUSTED_TEST_HOST=1 on an isolated trusted bench only.')
    with store.editor_lock(),ExitStack() as stack:
        rev,source,base=store.require_current(expected)
        known=registry(store.timeline(rev)[1],rev)
        if action=='inspect' and owner is None:
            return dict(revision=rev,programs=[dict(owner=p.owner,name=p.name,content_id=digest(requests(p))) for p in known.values()])
        if spec is None:
            spec=known.get(identifier(owner).upper())
            if spec is None:raise ToolError('ST owner not found in this revision')
        steps=requests(spec)
        content=digest(steps)
        summary=dict(revision=rev,owner=spec.owner,name=spec.name,content_id=content)
        if action=='inspect':return dict(summary,spec=spec.model_dump())
        same=spec.owner.upper() in known
        if same and content!=digest(requests(known[spec.owner.upper()])):
            raise ToolError('ST owner exists with a different definition. Choose a new owner or roll back.')
        if action in ('plan','apply'):
            token=digest([store.VERSION,rev,base['sha256'],'st',content])
            if action=='plan':
                return dict(summary,status='preview',plan_id=token,compiled=False,
                            changes=[] if same else ['isolate_example','object','structured'],
                            unit=steps[-1]['unit'],parameters=steps[0]['parameters'])
            if token!=plan_id:raise ToolError('ST plan mismatch')
            if same:return dict(summary,status='unchanged')
        if action=='test':
            # Never execute the edited project. Regenerate just this program and internal test vector.
            source,base=store.checked('baseline')
            steps=requests(spec,frames)
        req=dict(steps=[dict(op='isolate_example')]+steps)
        stage=stack.enter_context(store.stage_from(source,base['sha256']))
        if action!='verify':
            applied=store.invoke(stage.name,'apply',req)
            if not applied['results'][1]['created'] or not applied['results'][2]['created']:
                raise ToolError('Choose a new ST owner and program')
        saved=store.invoke(stage.name,'verify',req)
        if saved['changed']:raise ToolError('Unexpected changes on reopen')
        units=saved['results'][2]['units']
        scratch=stage
        if action=='apply':
            ready=store.folder_for(stage.name)
            verified=store.digest(ready)
            scratch=stack.enter_context(store.stage_from(ready,verified))
        folder=build(store,scratch)
        summary.update(compiled=True,imitation=True,warnings=False,plc_connections=0,reopened=True)
        if action=='test':
            if __package__:from . import demo_bench
            else:import demo_bench
            outputs=[[v['attribute_id'],v['name'],v['type']] for v in units[-1]['variables'] if v['direction']=='output']
            report=demo_bench.run(store,folder,outputs,{'finish':[0,frames[-1].scan+3]}, {},
                                  judge=lambda rows:evaluate(spec,frames,rows))
            return dict(summary,status='tested',runtime=report)
        if action=='apply':
            rec=store.publish(stage,base,'apply',verified_hash=verified,st_spec=spec.model_dump(),
                              content_id=content,plan_id=token)
            summary.update(previous=rev,revision=rec['revision'],sha256=rec['sha256'])
        return dict(summary,status='created' if action=='apply' else 'verified',units=units)
