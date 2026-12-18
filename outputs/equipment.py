"""Bounded local equipment layout, typed template settings, and type expansion checks."""
from pydantic import Field,StrictInt
from math import prod
if __package__:from . import native_program as n
else:import native_program as n
st=n.st
check=n.check
BASIC={'BOOL','INT','DINT','REAL'}
class Device(st.Model):
    name:str=Field(min_length=1,max_length=40)
    values:dict[str,st.Scalar]=Field(default_factory=dict,max_length=16)
class Panel(st.Model):
    name:str=Field(min_length=1,max_length=40)
    title:str=Field(min_length=1,max_length=44)
    value:str=Field(min_length=1,max_length=64)
    status:str=Field(min_length=1,max_length=64)
    unit:str=Field('',max_length=9)
    columns:StrictInt=Field(3,ge=1,le=4)

def evaluate(types,new,extensions):
    # Build dependency order independently of the order of declarations in a request.
    catalog={x['name']:x for x in types}
    catalog.update({s['name']:s for s in new})
    changed=[]
    for edit in extensions:
        t=next((x for x in types if x['id']==edit['id']),None)
        check(t and t['name'] not in changed,'unknown or repeated type ID')
        changed.append(t['name'])
        if t['kind']=='STRUCT':
            check(edit['length'] is None and edit['fields'] and len(t['fields'])+len(edit['fields'])<=24,'use append fields for STRUCT')
            names={f['name'].casefold() for f in t['fields']}
            for f in edit['fields']:
                check(st.identifier(f['name']).casefold() not in names,'duplicate field')
                names.add(f['name'].casefold())
            t['fields'].extend(edit['fields'])
        else:
            check(not edit['fields'] and edit['length'] and t['axes'][-1]['length']<edit['length']<=64,'only grow the final array axis')
            t['axes'][-1]['length']=edit['length']
    order=[];cost={};height={};active=set()
    def visit(key):
        if key in BASIC:return 1,0
        check(key in catalog and key not in active and len(active)<6,'unknown, recursive or overly deep type')
        if key not in cost:
            t=catalog[key];active.add(key)
            if t['kind']=='STRUCT':
                parts=[visit(p['type']) for p in t['fields']]
                check(0<len(parts)<=24,'unsupported structure')
                c=sum(x[0] for x in parts);h=max(x[1] for x in parts)+1
            else:
                check(t['element'] in BASIC or catalog.get(t['element'],{}).get('kind')=='STRUCT','array requires scalar or STRUCT')
                count=prod(x['length'] for x in t['axes'])
                check(0<count<=64 and len(t['axes'])<=3,'maximum 64 cells')
                child,level=visit(t['element']);c=child*count;h=level+1
            active.remove(key)
            check(c<=512 and h<=6,'expanded type limit 512 scalar cells or 6 levels')
            cost[key]=c;height[key]=h
            if 'id' not in t:order.append(t)
        return cost[key],height[key]
    for item in new:visit(item['name'])
    if extensions:
        for k in catalog:visit(k)
    return order

def graphic(name,kind,x,y,w,h,fill,text='',color='#112E45',font=18):
    return dict(name=name,kind=kind,x=x,y=y,width=w,height=h,fill=fill,text=text,color=color,font_size=font)

def screen(config,owner,names):
    st.identifier(config.name)
    check(1<=len(names)<=16 and all(0<len(n)<=20 for n in names),'screen requires 1..16 short device names')
    check(all(c.isprintable() for c in config.title+config.unit),'plain captions only')
    cols=min(config.columns,len(names))
    rows=(len(names)+cols-1)//cols
    check(rows<=6,'increase column count')
    width=32+cols*322;height=108+rows*156
    elements=[];bindings=[]
    def rect(key,x,y,w,h,color):elements.append(graphic(key,'Прямоугольник',x,y,w,h,color))
    def text(key,x,y,w,h,label,size,color):
        elements.append(graphic(key,'Текст',x,y,w,h,'#00000000',label,color,size))
    def bind(key,dev,attr,kind):bindings.append(dict(element=key,source=[owner,dev,attr],property=kind))
    rect('Header',0,0,width,76,'#102D42')
    title_size=min(26,int((width-110)/max(1,len(config.title))/.68))
    check(title_size>=14,'shorten title or increase columns')
    text('Heading',20,12,width-104,50,config.title,title_size,'#FFFFFF')
    text('Count',width-80,16,60,42,str(len(names)),23,'#77D8C4')
    for i,name in enumerate(names):
        x=24+(i%cols)*322;y=94+(i//cols)*156;k='Unit'+str(i+1)
        rect(k+'Back',x,y,306,140,'#FFFFFF')
        rect(k+'Base',x,y,6,140,'#98ACBB')
        rect(k+'Stripe',x,y,6,140,'#079A78')
        bind(k+'Stripe',name,config.status,'visible')
        text(k+'Number',x+16,y+10,36,28,f'{i+1:02}',15,'#547589')
        text(k+'Name',x+55,y+9,238,31,name,17,'#17354A')
        rect(k+'Rule',x+18,y+44,270,1,'#D7E4EA')
        text(k+'Value',x+16,y+54,176,47,'0',26,'#103C56')
        bind(k+'Value',name,config.value,'text')
        text(k+'Unit',x+196,y+60,94,36,config.unit or '—',15,'#527489')
        rect(k+'Idle',x+18,y+106,270,24,'#E4ECF1')
        text(k+'Off',x+20,y+106,266,24,'ВЫКЛ',14,'#425F70')
        rect(k+'Active',x+18,y+106,270,24,'#C6F3E4')
        text(k+'On',x+20,y+106,266,24,'ВКЛ',14,'#006248')
        for suffix in ('Active','On'):bind(k+suffix,name,config.status,'visible')
    win=dict(parent=[owner],name=config.name)
    return [dict(op='screen',**win,width=width,height=height,background='#E8F0F5',elements=elements),
            dict(op='bind',**win,bindings=bindings)]

def devices(raw,data):
    devices=raw.pop('equipment');config=raw.pop('screen')
    if not devices:
        check(not config,'screen requires equipment')
        return
    check(not raw['instances'] and raw['owner'],'provide owner and equipment instead of instances')
    params={p['name']:p for p in (data['template'] or raw)['parameters']}
    raw['instances']=[d['name'] for d in devices]
    raw['presets']=[]
    for d in devices:
        tags=[]
        for key,v in sorted(d['values'].items()):
            p=params.get(key)
            check(p and p['type'] in BASIC and not p.get('sources'),'unknown, linked or non-scalar setting')
            tags.append(dict(name=key,type=p['type'],value=str(st.number(p['type'],v))))
        raw['presets'].append(tags)
    if config:
        check(params.get(config['status'],{}).get('type')=='BOOL' and params.get(config['value'],{}).get('type') in BASIC-{'BOOL'},'need BOOL status and numeric value')
        raw['panel']=screen(Panel(**config),raw['owner'],raw['instances'])

def verify_panel(panel,steps,instances):
    screen=panel['screen'];bindings=panel['bindings']
    check(screen['id']==bindings['id'] and len(screen['elements'])==len(steps[0]['elements']) and len(bindings['bindings'])==len(steps[1]['bindings']),'panel counts')
    sources={(i['owner'],i['name'],p['name']):p['id'] for i in instances for p in i['parameters']}
    keys={x['name']:x['id'] for x in screen['elements']}
    for item,b in zip(bindings['bindings'],steps[1]['bindings']):
        check(item['signal_id']==sources.get(tuple(b['source'])) and item['element_id']==keys[b['element']],'panel wiring')

class PanelQuery(st.Model):
    owner:str=Field(min_length=1,max_length=40)
    screen:Panel
    instance_ids:list[StrictInt]=Field(min_length=1,max_length=16)

def project_panel(data,spec):
    check(data['template'] and not data['truncated'] and len(set(spec.instance_ids))==len(spec.instance_ids),'select a complete template and unique instances')
    devices=[]
    for k in spec.instance_ids:
        row=next((i for i in data['instances'] if i['id']==k),None)
        check(row and row['local'] and row['owner']==spec.owner and st.identifier(row['name']),'select local named equipment under the same owner')
        devices.append(row)
    return screen(spec.screen,st.identifier(spec.owner),[i['name'] for i in devices]),devices

def svg(steps,instances):
    from html import escape
    layout,bindings=steps
    width,height=layout['width'],layout['height']
    signals={(i['owner'],i['name'],p['name']):p['value'] for i in instances for p in i['parameters']}
    lookup={b['element']:(b['property'],signals.get(tuple(b['source']))) for b in bindings['bindings']}
    out=[f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}" font-family="Segoe UI,Arial,sans-serif">',
         '<rect width="100%" height="100%" fill="'+layout['background']+'"/>']
    for e in layout['elements']:
        prop,value=lookup.get(e['name'],(None,None))
        if prop=='visible' and value!='True':continue
        x,y,w,h=(e[k] for k in ('x','y','width','height'))
        if e['kind']=='Текст':
            label=escape((value or '—') if prop=='text' else e['text'])
            out.append(f'<text x="{x+w/2}" y="{y+h/2+e["font_size"]*.34}" font-size="{e["font_size"]}" text-anchor="middle" fill="{e["color"]}">{label}</text>')
        else:out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{e["fill"]}"/>')
    return ''.join(out)+'</svg>'

def fixture(rows,spec):
    from math import isclose
    attrs=[dict(name='ScanNo',type='INT',value='0')]
    pins=[dict(name='ScanNo',type='INT',direction='output',initial='0')]
    body=['ScanNo := ScanNo + 1;']
    samples=[];flags=[];feeds=[];mapping=[]
    for j,row in enumerate(rows):
        for label,key,items in [('Setting',spec.screen.value,samples),('Enabled',spec.screen.status,flags)]:
            p=next((p for p in row['parameters'] if p['name']==key),None)
            check(p and not p['sources'] and p['type'] in BASIC and p['value'] is not None,'replay needs an unlinked scalar')
            t=p['type']
            check((t=='BOOL')==(label=='Enabled'),'expected numeric value and Boolean status')
            value=p['value'].replace(',','.')
            expected=value=='True' if t=='BOOL' else float(value) if t=='REAL' else int(value)
            initial='False' if t=='BOOL' else '0'
            slot='Machine'+str(j)
            items.append(dict(name=slot,type=t,value=value))
            src='Feed'+label+str(j);out='Read'+label+str(j)
            feeds.append(dict(input=src,output=label,instance=slot))
            pins.extend([dict(name=src,type=t,initial=initial,direction='input'),dict(name=out,type=t,initial=initial,direction='output')])
            body.append(out+' := '+src+';')
            attrs.append(dict(name=out,type=t,value=initial))
            mapping.append(dict(instance=row['id'],parameter=p['id'],signal=out,expected=expected))
    unit=dict(name='PanelProbe',variables=pins,blocks=[],definitions=[],body='\n'.join(body),feeds=feeds)
    cfg=Panel(name='EquipmentWindow',title='Equipment',value='Setting',status='Enabled',columns=spec.screen.columns)
    panel=screen(cfg,'DataBench',[x['name'] for x in samples])
    steps=[dict(op='isolate_example'),dict(op='object',name='DataBench',parent=[],parameters=attrs),
           dict(op='sample_objects',samples=samples,flags=flags,parameters=[dict(name='Setting',type=samples[0]['type'],value='0')]),
           *panel,dict(op='startup',name=cfg.name,parent=['DataBench']),dict(op='structured',parent=['DataBench'],unit=unit)]
    def judge(trace):
        by={r['ScanNo']:r for r in trace if type(r.get('ScanNo')) is int}
        checks=[]
        for i in (30,40,50):
            for item in mapping:
                v=by.get(i,{}).get(item['signal']);wanted=item['expected']
                ok=type(v) is type(wanted) and v==wanted
                if type(wanted) is float and type(v) in (int,float):ok=isclose(v,wanted,rel_tol=1e-6,abs_tol=1e-7)
                checks.append(dict(item,scan=i,actual=v,passed=ok))
        return dict(passed=all(c['passed'] for c in checks),passed_count=sum(c['passed'] for c in checks),
                    checks=checks,bindings=len(panel[1]['bindings']),visual_render_checked=False)
    return dict(steps=steps),judge
