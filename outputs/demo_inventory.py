"""Semantic inventory of the Examples Objects tree. No SQL is accepted from callers."""
from collections import Counter,defaultdict
from mcp.server.mcpserver.exceptions import ToolError

OBJECTS=67
MAIN=72104
V='MasterSCADA.View.'
KIND={'MasterSCADA.Object':'object','MasterSCADA.ObjectInstance':'instance','GroupItem':'group',
      'GroupItemInInstance':'group','MasterSCADA.Attribute':'parameter',
      V+'ViewDeclarationInObject':'screen',V+'ViewUsage':'element'}
CONTAINERS={'MasterSCADA.Objects','MasterSCADA.Resources',V+'ViewDeclarationInObjects',
            V+'Parameters',V+'Elements',V+'Connections',V+'ViewUsageParameters'}
LABELS={'DisplayName','RefName','MasterSCADA.Var.Type','MasterSCADA.Var.InitialValue',
        'Designer.Font.Stroke','Designer.Element.Fill'}
NUMBERS={'DefId','MasterSCADA.Program.DisableExecution','Designer.Font.Size'}|{
    'Designer.Layout.'+key for key in ('X','Y','Width','Height','Z')}


def inventory(q,*,diagnostic=False):
    types=dict(q('select typeid,name from types'))
    names={n:i for i,n in types.items()}
    nodes={}
    attrs=defaultdict(dict)
    links=defaultdict(lambda:defaultdict(list))
    def load(ids):
        ids=sorted(set(ids)-nodes.keys())
        if len(ids)+len(nodes)>50000:
            raise ToolError('Examples tree exceeds 50000 items')
        for start in range(0,len(ids),300):
            part=ids[start:start+300]
            where=' in ('+','.join('?'*len(part))+')'
            for i,t in q('select itemid,typeid from items where itemid'+where,*part):
                nodes[i]=types[t]
            for i,j,t in q('select sourceid,targetid,typeid from links where sourceid'+where+' order by 1,2',*part):
                links[i][types[t]].append(j)
            for table,keys in [('propsstr',LABELS),('propsnum',NUMBERS),('propsblob',{'Designer.Font.Text'})]:
                tids=[names[k] for k in keys if k in names]
                if not tids:continue
                sql='select itemid,typeid,"VALUE" from '+table+' where itemid'+where+' and typeid in ('+','.join('?'*len(tids))+')'
                for i,t,v in q(sql,*part,*tids):
                    if v is not None:
                        attrs[i][types[t]]=v.decode('utf-16-le') if table=='propsblob' else (int(v) if table=='propsnum' else str(v))
    def name(i):
        return attrs[i].get('DisplayName') or attrs[i].get('RefName')
    def first(i,k):
        values=links[i][k]
        return values[0] if values else None
    def children(i):
        return links[i]['Own']
    def traverse(roots,allowed):
        layer=set(roots)
        seen=set()
        while layer:
            load(layer)
            seen.update(layer)
            layer={j for i in layer if nodes[i] in allowed for j in children(i)}-seen
        return seen
    load([MAIN])
    project=traverse([OBJECTS],CONTAINERS|{k for k,v in KIND.items() if v!='parameter'})
    # Include ST pins of additions in the Examples allocation range.
    st='MasterSCADA.Program.'
    sim_programs=set()
    sim_pins=set()
    for obj in list(project):
        if nodes[obj]!='MasterSCADA.Object' or obj<140000:continue
        for res in children(obj):
            if nodes[res]!='MasterSCADA.Resources':continue
            for group in children(res):
                if nodes[group]!=st+'Programs':continue
                more=traverse([group],{st+'Programs',st+'ProgramST',st+'ProgramFBD',st+'ProgramLD',st+'POUParametersNode'})
                for pr in children(group):
                    if nodes[pr] in (st+'ProgramST',st+'ProgramFBD',st+'ProgramLD') and pr>=140000:
                        sim_programs.add(pr)
                        sim_pins.update(j for box in children(pr) if nodes[box]==st+'POUParametersNode'
                                        for j in children(box) if name(j) and nodes[j]==st+'Param')
    refs={i:first(i,'Reference') for i in project if nodes[i] in ('MasterSCADA.ObjectInstance',V+'ViewUsage')}
    templates=traverse({r for i,r in refs.items() if r and nodes[i]=='MasterSCADA.ObjectInstance'},
                       {'MasterSCADA.Object','GroupItem'})
    load({r for r in refs.values() if r}|{t for i in project|templates for t in links[i]['MasterSCADA.HasType']})
    if nodes[OBJECTS]!='MasterSCADA.Objects' or nodes[MAIN]!=V+'Screen':
        raise ToolError('Unexpected Examples schema')
    rows={}
    pins={}
    edges=[]
    connections=set()
    hmi=dict(owners={},invalid=[],startup_targets=list(links[MAIN]['Reference']),main_id=MAIN)
    signals=defaultdict(list)
    visited=set()
    def walk(i,parent,path,template=None):
        if i not in nodes:return
        if i in visited:
            raise ToolError('Ambiguous ownership or cycle')
        visited.add(i)
        kind=KIND.get(nodes[i])
        if i in sim_programs:kind='object'
        if i in sim_pins:kind='parameter'
        n=name(i)
        p=attrs[i]
        if kind:
            path=path+[n or '#'+str(i)]
            r=rows[i]=dict(id=i,parent_id=parent,kind=kind,name=path[-1],path=path,internal_type=nodes[i])
            if kind=='object':
                r['execution_disabled']=bool(p.get('MasterSCADA.Program.DisableExecution',0))
            if kind in ('instance','element'):
                template=refs[i]
                r.update(template_id=template,template=name(template))
            if kind=='parameter':
                inherited=attrs[template]
                type_id=first(i,'MasterSCADA.HasType') or first(template,'MasterSCADA.HasType')
                r.update(data_type=p.get('MasterSCADA.Var.Type') or inherited.get('MasterSCADA.Var.Type') or name(type_id),
                         initial_value=p.get('MasterSCADA.Var.InitialValue',inherited.get('MasterSCADA.Var.InitialValue')))
                if template:r['definition_id']=template
                if type_id:r['data_type_id']=type_id
            if kind=='screen':
                config={attrs[j].get('DefId'):attrs[j].get('MasterSCADA.Var.InitialValue') for c in children(i)
                        if nodes[c]==V+'Parameters' for j in children(c)}
                def size(key):
                    try:return int(config[key]) if config.get(key) is not None else (None if diagnostic else 0)
                    except (ValueError,TypeError):
                        if diagnostic:return None
                        raise ToolError('Invalid screen size '+str(i))
                r.update(width=size(2),height=size(3),background=config.get(13),startup=i in links[MAIN]['Reference'])
            if kind=='element':
                for k in ('X','Y','Width','Height','Z'):
                    r[k.lower()]=p.get('Designer.Layout.'+k,None if diagnostic and k in ('Width','Height','Z') else 0)
                r.update(fill=p.get('Designer.Element.Fill','#00000000'))
                if 'Designer.Font.Text' in p:
                    r.update(text=p['Designer.Font.Text'],color=p.get('Designer.Font.Stroke'),font_size=p.get('Designer.Font.Size'))
            parent=i
        elif nodes[i]==V+'Param' and parent in rows and rows[parent]['kind']=='element':
            pins[i]=(parent,n)
        elif nodes[i]==V+'Connection':
            connections.add(i)
            if diagnostic:hmi['owners'][i]=parent
        elif nodes[i] not in CONTAINERS and nodes[i] not in (st+'Programs',st+'POUParametersNode'):
            return
        for conn in links[i]['Scheme.InLink']:
            signals[conn].append(i)
        if kind=='parameter':return
        for child in children(i):
            match=None
            if template and kind in ('instance','group') and name(child):
                candidates=[j for j in children(template) if name(j)==name(child)]
                if len(candidates)==1:match=candidates[0]
            walk(child,parent,path,match)
    walk(OBJECTS,None,[])
    def endpoint(i):
        item,prop=pins.get(i,(i,None))
        if item not in rows:
            if diagnostic:return dict(id=item,path=[])
            raise ToolError('Unresolved connection endpoint '+str(i))
        return dict(id=item,path=rows[item]['path'],**(dict(property=prop,pin_id=i) if prop else {}))
    for conn in sorted(connections):
        incoming=signals[conn]
        outgoing=links[conn]['Scheme.OutLink']
        if len(incoming)!=1 or len(outgoing)!=1:
            if diagnostic:
                hmi['invalid'].append(dict(id=conn,incoming=len(incoming),outgoing=len(outgoing)))
                continue
            raise ToolError('Invalid connection '+str(conn))
        src,dst=incoming[0],outgoing[0]
        edges.append(dict(id=conn,kind='command' if src in pins else 'binding',source=endpoint(src),target=endpoint(dst)))
    for i in sorted(rows):
        if rows[i]['kind']=='parameter':
            for provider in links[i]['MasterSCADA.ReadValue']:
                edges.append(dict(id=None,kind='read_value',source=endpoint(provider),target=endpoint(i)))
    items=sorted(rows.values(),key=lambda r:(r['path'],r['id']))
    summary=dict(counts=dict(Counter(r['kind'] for r in items)),links=dict(Counter(e['kind'] for e in edges)),
                 data_types=dict(Counter(r.get('data_type') or 'unknown' for r in items if r['kind']=='parameter')),
                 startup_screen_id=first(MAIN,'Reference'),total_items=len(items),total_connections=len(edges))
    return dict(summary=summary,items=items,connections=edges,**(dict(_hmi=hmi) if diagnostic else {}))


def fold(value):
    return value.casefold().replace('ё','е')


def search(data,query,kind,prefix):
    if len(query)>256 or len(prefix)>36:
        raise ToolError('Search query or prefix too long')
    q=fold(query.strip())
    prefix=list(map(fold,prefix))
    for item in data['items']:
        if kind and item['kind']!=kind:continue
        if prefix and prefix!=list(map(fold,item['path'][:len(prefix)])):continue
        fields=[item.get(k) or '' for k in ('name','internal_type','template','text','data_type')]
        if not q or q==str(item['id']) or q in fold('/'.join(item['path'])) or any(q in fold(x) for x in fields):
            yield item


def page(records,offset,limit):
    if not 0<=offset<=100000 or not 1<=limit<=100:
        raise ToolError('Use offset 0..100000 and limit 1..100')
    end=offset+limit
    return dict(total=len(records),offset=offset,next_offset=end if end<len(records) else None,results=records[offset:end])