"""One-page, parameter-bound MasterSCADA reports. No SQL, scripts or imported templates."""
import base64, hashlib, json, math, re
from html import escape
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictFloat, StrictBool
from mcp.server.mcpserver.exceptions import ToolError
if __package__:from . import demo_store as store
else:import demo_store as store

class Row(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    source:list[str]=Field(min_length=2,max_length=32)
    label:str=Field(min_length=1,max_length=42)
    unit:str=Field(default='',max_length=12)
    decimals:StrictInt|None=Field(default=0,ge=0,le=6,description='null for BOOL, 0 for integers, 0..6 for REAL')

class Sheet(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    title:str=Field(min_length=1,max_length=52)
    subtitle:str=Field(default='',max_length=78)
    rows:list[Row]=Field(min_length=1,max_length=20)

def check(condition,message):
    if not condition:raise ToolError('Report: '+message)

def path(parts,minimum=1):
    check(minimum<=len(parts)<=32 and all(re.fullmatch(r'[A-Za-zА-Яа-яЁё_][A-Za-zА-Яа-яЁё_0-9 -]{0,63}',s)
          and s==s.strip() for s in parts),'invalid object path or name')
    return parts

def validate(sheet):
    used=set()
    for row in sheet.rows:
        key=tuple(s.casefold() for s in path(row.source,2))
        check(key not in used,'duplicate source')
        used.add(key)
    labels=[sheet.title,sheet.subtitle]+[s for row in sheet.rows for s in (row.label,row.unit)]
    for s in labels:
        check(s==s.strip() and all(c.isprintable() and c not in '{}<>\\' for c in s),'plain text only, no expressions or markup')
    return sheet.model_dump()

def samples(sheet,values):
    validate(sheet)
    check(len(values)==len(sheet.rows),'one test value per row')
    for i,(row,v) in enumerate(zip(sheet.rows,values),1):
        ok=type(v) is bool if row.decimals is None else type(v) in (float,int) and abs(v)<=1e12 and math.isfinite(v)
        check(ok,'expected matching BOOL or finite number at row '+str(i))
    return values

def preview(sheet,values):
    validate(sheet)
    if values is not None:samples(sheet,values)
    out=['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 840 1188" width="840" height="1188" font-family="Arial" text-anchor="middle" fill="#193548">',
         '<rect width="840" height="1188" fill="white"/>']
    def text(x,y,s,size=14,bold=False):
        weight='bold' if bold else 'normal'
        out.append(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}">{escape(s)}</text>')
    def rect(y,h,fill):
        out.append(f'<rect x="40" y="{y}" width="760" height="{h}" fill="{fill}"/>')
    rect(40,60,'#d5e9f2')
    text(420,77,sheet.title,21,True)
    text(420,125,sheet.subtitle)
    rect(140,40,'#d5e9f2')
    for x,k in zip((64,288,576,732),('№','Показатель','Значение','Ед. изм.')):text(x,165,k,14,True)
    for i,r in enumerate(sheet.rows):
        y=180+40*i
        if not i%2:rect(y,40,'#eff5f8')
        val=f'Value{i+1:02}' if values is None else str(values[i]) if r.decimals is None else format(values[i],f'.{r.decimals}f').replace('.',',')
        for x,k in zip((64,288,576,732),(str(i+1),r.label,val,r.unit)):text(x,y+25,k,14,x==576)
    text(420,y+90,'Оператор ______________________          Подпись __________________')
    text(420,1100,'Предпросмотр макета · без подключения к оборудованию',13)
    return dict(svg=''.join(out)+'</svg>',mode='fields' if values is None else 'sample',
                editor_verified=False,rows=len(sheet.rows))

def proof(sheet,values):
    request=dict(sheet=validate(sheet),values=samples(sheet,values))
    with store.editor_lock():
        result=store.invoke('0'*32,'report_sample',request)
        data=base64.b64decode(result['pdf'],validate=True)
        check(len(data)<=2097152 and data.startswith(b'%PDF-') and b'%%EOF' in data[-256:],'invalid PDF')
        digest=hashlib.sha256(data).hexdigest()
        directory=store.lab/'proofs'
        directory.mkdir(exist_ok=True)
        store.local(directory,directory=True)
        target=directory/(digest+'.pdf')
        if not target.exists():
            with target.open('xb') as f:f.write(data)
        check(store.sha(target)==digest,'file mismatch')
        return dict(mode='synthetic',pages=1,values=result['lines'],file=str(target),sha256=digest,bytes=len(data))

def execute(mode,revision,parent,name=None,sheet=None,plan_id=None):
    op={'list':'report_list','read':'report_read','plan':'report','apply':'report'}[mode]
    step=dict(op=op,parent=path(parent))
    if name is not None:step['name']=path([name])[0]
    if sheet is not None:step['sheet']=validate(sheet)
    check(bool(re.fullmatch('baseline|[0-9a-f]{32}',revision)),'invalid revision')
    with store.editor_lock():
        rev,src,base=store.require_current(revision)
        scope=[store.VERSION,rev,base['sha256'],step]
        token=hashlib.sha256(json.dumps(scope,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        if mode=='apply':check(token==plan_id,'stale or different plan')
        with store.stage_from(src,base['sha256']) as stage:
            def invoke(task):
                result=store.invoke(stage.name,task,dict(steps=[step]))
                check(len(result['results'])==1,'unexpected result count')
                return result['changed'],result['results'][0]
            editing=mode in ('apply','plan')
            changed,row=invoke('apply' if editing else 'verify')
            answer=dict(revision=rev,parent=parent,saved=False,**row)
            if not editing:
                check(not changed,'read changed the project')
                return answer
            check(changed==(row['action'] in ('create','update')),'action mismatch')
            check(row['report']['sheet']==step['sheet'],'sheet mismatch')
            if changed:
                again,read=invoke('verify')
                check(not again and read['report']==row['report'],'reopen mismatch')
            answer.update(verified=True,plan_id=token)
            if mode=='apply' and changed:
                verified=store.digest(store.folder_for(stage.name))
                store.publish(stage,base,'apply',verified_hash=verified,plan_id=token,steps=1,changed_steps=1,operations=[op])
                answer.update(saved=True,revision=stage.name)
            return answer

class Selection(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    parent:list[str]
    name:str

def select(job,selection):
    step=dict(op='report_read',parent=path(selection.parent),name=path([selection.name])[0])
    state=store.invoke(job,'verify',dict(steps=[step]))
    check(not state['changed'],'unexpected edit')
    return state['results'][0]['report']

def verify_template(folder,report):
    file=store.local(folder/'cfg'/'templates'/(str(int(report['id']))+'.json'))
    check(file.stat().st_size<=2097152,'template too large')
    return check_template(file.read_bytes(),report)

def check_template(data,report):
    try:
        tree=json.loads(data,object_pairs_hook=store.unique_fields,parse_constant=store.reject_constant)
        check(tree['ReportDescription']=='MCP.Readings.v1' and tree['CalculationMode']=='Interpretation','compiled report type')
        source,=tree['Dictionary']['DataSources'].values()
        cols={x['Name']:x for x in source['Columns'].values()}
        page,=tree['Pages'].values()
        cells={x['Name']:x for x in page['Components'].values()}
        check(source['Ident']=='ScadaVariableSource' and len(cols)==len(source['Columns'])==len(report['bindings']),'compiled sources')
        check(len(cells)==len(page['Components'])==report['cells'],'compiled cell count')
        def value(key):
            cell=cells[key]
            check(cell['Ident']=='StiText','unexpected cell')
            return cell.get('Text',{}).get('Value','')
        spec=report['sheet']
        check(value('Title')==spec['title'] and value('Subtitle')==spec['subtitle'],'compiled title')
        for b,r in zip(report['bindings'],spec['rows'],strict=True):
            key=b['column']
            check(cols[key]['Scada']['Ref']==str(b['parameter_id']),'compiled parameter mismatch: '+key)
            check(value('Reading'+key)==b['expression']=='{'+source['Name']+'.'+key+'}','compiled expression')
            check(value('Label'+key)==r['label'] and value('Unit'+key)==r['unit'],'compiled caption')
            if r['decimals'] is not None:
                fmt=cells['Reading'+key]['TextFormat']
                check(fmt['Ident']=='StiNumberFormatService' and fmt.get('DecimalDigits',2)==r['decimals'] and
                      fmt['UseLocalSetting'] is False,'compiled number format')
        return dict(id=report['id'],name=report['name'],sha256=hashlib.sha256(data).hexdigest(),
                    checked_links=len(cols),checked_cells=len(cells),engine_version=tree.get('ReportVersion'))
    except (KeyError,ValueError,AttributeError,TypeError) as exc:
        raise ToolError('Report: unexpected compiled template') from exc
