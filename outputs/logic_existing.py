"""Analyse native local ST declarations. Never emit external calls for execution."""
import re
from types import SimpleNamespace as NS
if __package__:from . import demo_st as st
else:import demo_st as st

WIDTH={'BYTE':8,'WORD':16,'DWORD':32,'LWORD':64}
SYSTEM={'SYSTEM_'+k+'_PARAM':{'Value':k,'StatusCode':'DWORD'} for k in (*WIDTH,'REAL','DINT','BOOL')}
KNOWN={'PlaySound':st.ports(dict(Play='BOOL',Rep='BOOL',Sound='STRING',Stop='BOOL'),{}),
       'EventsCounter':st.ports(dict(Filter='STRING',IsGlobal='BOOL',Ack='BOOL'),dict(Count='DINT',Exists='BOOL'))}
TYPES=set(WIDTH)|set(SYSTEM)|{'BOOL','INT','DINT','REAL','DT','TIME','STRING','UINT','UDINT','LREAL'}

class Existing(st.Parser):
    numeric=st.Parser.numeric+tuple(WIDTH)+('UINT','UDINT','LREAL')
    def read_variable(self):
        name=self.take();typ=self.vars[name].type
        if typ in SYSTEM and self.peek()=='.':
            self.take();field=self.take()
            if field not in SYSTEM[typ]:self.error('Unknown system parameter field')
            self.fields.append(dict(variable=name,field=field,type=SYSTEM[typ][field]))
            typ=SYSTEM[typ][field]
        if typ in WIDTH and self.peek()=='.':
            self.take()
            if not self.peek().isdigit() or len(self.peek())>2 or int(self.peek())>=WIDTH[typ]:
                self.error('Bit index out of range for '+typ)
            self.bits.append(dict(variable=name,bit=int(self.peek()),token=self.pos+1))
            self.take()
            return 'BOOL'
        return typ

def extended(u):
    return bool(u.get('comments') or u.get('locals') or
                any(p['access']=='InOut' or p['type'] not in ('BOOL','INT','DINT','REAL') for p in u['pins']) or
                any(not x['custom'] and x['type'] in KNOWN for x in u['instances']))

def analyse(u,units):
    if not u['body']:raise ValueError('Missing visible ST')
    vars=[];lib=dict(st.STANDARD);seen=set();external=[]
    for p in [*u['pins'],*u.get('locals',[])]:
        name=st.identifier(p['name'].replace(' ','_'))
        if name.upper() in seen or p['type'] not in TYPES:raise ValueError('Unsupported declaration '+name)
        seen.add(name.upper())
        direction=p.get('access','Local').lower()
        if direction not in ('input','output','inout','local'):raise ValueError('Unsupported access')
        vars.append(NS(name=name,direction=direction,type=p['type']))
    blocks=[]
    for b in u['instances']:
        name=st.identifier(b['name']);t=b['type']
        if name.upper() in seen:raise ValueError('Duplicate declaration')
        seen.add(name.upper())
        if b['custom']:
            child=units.get(b['template'])
            if not child or t!=child['name'] or t in st.STANDARD or any(p['access']=='InOut' for p in child['pins']):
                raise ValueError('Unsupported nested signature')
            lib[t]=st.ports(*({p['name']:p['type'] for p in child['pins'] if p['access']==a} for a in ('Input','Output')))
        elif t in KNOWN:
            lib[t]=KNOWN[t];external.append(b['id'])
        elif t not in st.STANDARD:raise ValueError('Unknown library signature')
        blocks.append(NS(name=name,type=t))
    parser=Existing(NS(body=u['body'],variables=vars,blocks=blocks),lib)
    parser.bits=[];parser.fields=[]
    if parser.ts[-1:]==['END_IF']:parser.ts.append(';')
    parser.parse()
    return dict(bits=parser.bits,fields=parser.fields,external_signatures=external)

def patch(u,units,token,expected,value):
    if not u['body'] or not token or not expected or not value:raise ValueError('Invalid token request')
    info=analyse(u,units)
    if info['external_signatures']:raise ValueError('External calls are inspection only')
    spans=[v for v in st.TOKEN.finditer(u['body']) if not v[0].isspace() and not v[0].startswith(('(*','//'))]
    if token>len(spans) or spans[token-1][0]!=expected:raise ValueError('Stale token or wrong spelling')
    groups=[{'AND','OR','XOR'},{'TRUE','FALSE'},{'<>','=','<','>','<=','>='}]
    bit=any(b['token']==token for b in info['bits'])
    duration=all(re.fullmatch(r'T#[0-9]{1,7}(?:ms|s)',v) for v in (expected,value))
    if value==expected or not (any({expected,value}<=g for g in groups) or duration or
              bit and re.fullmatch(r'0|[1-9][0-9]?',value)):
        raise ValueError('Expected same-family operator, Boolean, bit index or time preset')
    span=spans[token-1];old=u['body']
    u['body']=old[:span.start()]+value+old[span.end():]
    if len(u['body'])>8192:raise ValueError('ST size limit')
    analyse(u,units)
    return span.start()

def editable_tokens(u):
    if not u.get('body'):return []
    spans=[v for v in st.TOKEN.finditer(u['body']) if not v[0].isspace() and not v[0].startswith(('(*','//'))]
    return [dict(token=i+1,text=v[0],line=1+u['body'].count('\n',0,v.start()))
            for i,v in enumerate(spans) if v[0] in ('AND','OR','XOR','TRUE','FALSE','<>','=','<','>','<=','>=') or
            v[0].startswith('T#') or (i and spans[i-1][0]=='.' and v[0].isdigit())]
