"""Compare one committed Examples window to the pinned scenario, without running C#."""
from collections import Counter,defaultdict

if __package__:
    from .demo_graph import BUTTONS
else:
    from demo_graph import BUTTONS

SECTIONS=('screen','instances','elements','bindings','commands')
PROPERTIES={'visible':('Designer.Layer.IsVisible','BOOL'),
            'mode':('Designer.Font.Text','Mode'),'text':('Designer.Font.Text','REAL')}
LAYOUT=('x','y','width','height','z','text','font_size','fill','color')


def argb(value):
    if not isinstance(value,str):return value
    return ('#FF'+value[1:] if len(value)==7 and value.startswith('#') else value).upper()


def graphic(item):
    result={k:item.get(k) for k in LAYOUT}
    for key in ('fill','color'):result[key]=argb(result[key])
    result['template']=item.get('template')
    return result


def expected(meta,steps):
    design=next(s for s in steps if s['op']=='screen')
    layout=dict(width=design['width'],height=design['height'],background=argb(design['background']))
    if any(s['op']=='startup' for s in steps):
        layout.update(startup=True,startup_count=1)
    result={key:{} for key in SECTIONS}
    result['screen'][tuple(meta['screen'])]=layout
    for ref in meta['instances']:
        result['instances'][tuple(ref['path'])]=dict(template=ref['template'])
    for z,item in enumerate(design['elements'],1):
        path=tuple(meta['screen']+[item['name']])
        result['elements'][path]=graphic(dict(item,template=item['kind'],z=z,fill=item.get('fill','#00000000')))
    for step in steps:
        for b in step.get('bindings',[]):
            path=tuple(meta['screen']+[b['element']])
            prop,kind=PROPERTIES[b['property']]
            result['bindings'][path]=dict(source=b['source'],target=list(path),property=prop,
                                          data_type=kind,parameter_count=1,pin=True,owner=True)
        for c in step.get('commands',[]):
            path=tuple(meta['screen']+[c['element']])
            result['commands'][path]=dict(source=list(path),target=c['target'],property='Designer.Layout.IsChecked',
                                          data_type='BOOL',parameter_count=1,pin=True,owner=True,
                                          button_action=BUTTONS[result['elements'][path]['template']])
    # The fixed JSON files specify one link of each kind at most per graphic.
    if any(len(result[k])!=meta[k] for k in ('elements','bindings','commands')):
        raise ValueError('Duplicate entries in built-in scenario')
    return result


def observed(g,wanted):
    values={key:defaultdict(list) for key in SECTIONS}
    screen_path=next(iter(wanted['screen']))
    roots=[]
    names=Counter()
    starts=0
    for node in g.items.values():
        path=tuple(node['path'])
        kind=node['kind']
        if kind=='screen':
            starts+=int(bool(node.get('startup')))
            if path==screen_path:roots.append(node)
        elif kind=='instance' and path in wanted['instances']:
            values['instances'][path].append(dict(template=node.get('template')))
        elif kind=='parameter':names[path]+=1

    def belongs(item):
        # A library parameter can live under one or more nested groups.
        path=tuple(item['path'])
        for prefix in wanted['instances']:
            if path[:len(prefix)]!=prefix:continue
            current=item
            for _ in range(len(path)):
                if current['kind']=='instance':return tuple(current['path'])==prefix
                current=g.items.get(current.get('parent_id'))
                if not current:break
            return False
        return True

    for node in roots:
        layout=dict(width=node.get('width'),height=node.get('height'),background=argb(node.get('background')))
        if 'startup' in wanted['screen'][screen_path]:
            layout.update(startup=node.get('startup'),startup_count=starts)
        values['screen'][screen_path].append(layout)
        for i in g.children.get(node['id'],()):
            item=g.items[i]
            if item['kind']!='element':continue
            path=tuple(item['path'])
            values['elements'][path].append(graphic(item))
            for key,edges,element_side,peer in (
                ('bindings',g.incoming.get(i,()),'target','source'),
                ('commands',g.outgoing.get(i,()),'source','target')):
                for index in edges:
                    edge=g.describe(index)
                    pin=edge[element_side]
                    param=edge[peer]
                    signal=g.items[param['id']]
                    record=dict(source=edge['source']['path'],target=edge['target']['path'],
                                property=pin.get('property'),data_type=param.get('data_type'),
                                parameter_count=names[tuple(param['path'])],owner=belongs(signal),
                                pin=type(pin.get('pin_id')) is int and pin['pin_id']>0)
                    if key=='commands':record['button_action']=edge.get('button_action')
                    values[key][path].append(record)
    return values


def check(g,meta,steps):
    wanted=expected(meta,steps)
    actual=observed(g,wanted)
    rows=[]
    totals={}
    for section in SECTIONS:
        group=wanted[section]
        seen=actual[section]
        counts=Counter()
        for path in sorted(group.keys()|seen.keys()):
            goal=group.get(path)
            matches=seen.get(path,[])
            item=matches[0] if len(matches)==1 else None
            fields=[]
            if len(matches)>1:
                status='ambiguous'
                item=dict(count=len(matches),sample=matches[:3])
            elif goal is None:status='unexpected'
            elif item is None:status='missing'
            else:
                fields=sorted(k for k in goal if goal[k]!=item[k] or isinstance(goal[k],bool)!=isinstance(item[k],bool))
                status='different' if fields else 'match'
            counts[status]+=1
            rows.append(dict(section=section,path=list(path),status=status,fields=fields,
                             expected=goal,actual=item))
        totals[section]=dict(expected=len(group),actual=sum(map(len,seen.values())),
                             matched=counts['match'],differences=sum(counts.values())-counts['match'])
    counts=Counter(r['status'] for r in rows)
    summary=dict(matches=counts['match']==len(rows),checked=len(rows),differences=len(rows)-counts['match'],
                 by_status={key:counts[key] for key in ('match','missing','unexpected','different','ambiguous')},
                 sections=totals)
    return summary,rows
