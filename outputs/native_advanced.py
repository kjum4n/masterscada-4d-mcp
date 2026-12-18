"""Plan and verify stateful edits, LAD branches and layered FBD layout."""
import copy
if __package__:from . import native_topology as t
else:import native_topology as t
P=t.P
check=t.check
BRANCH={'insert_branch','add_arm','remove_arm','remove_branch'}
OPS=BRANCH|{'tune','layout'}

def positions(d,ox=200,oy=100):
    nodes=d['nodes']
    check(d['language']=='FBD' and 1<=len(nodes)<=128 and all(x['kind']==P+'POUTypeUsage' for x in nodes),'expected 1..128 FBD blocks')
    owner={p['port']['id']:x['id'] for x in nodes for p in x['ports']}
    pred={x['id']:set() for x in nodes}
    for a,b in t.wires(d).values():
        if a in owner and b in owner:pred[owner[b]].add(owner[a])
    depth={}
    def layer(k,stack):
        check(k not in stack,'layout requires an acyclic graph')
        if k not in depth:depth[k]=1+max((layer(x,stack|{k}) for x in pred[k]),default=-1)
        return depth[k]
    for k in pred:layer(k,set())
    placed={};result=[]
    for col in sorted(set(depth.values())):
        group=[x for x in nodes if depth[x['id']]==col]
        def priority(x):
            parents=pred[x['id']]
            return (sum(placed[p] for p in parents)/len(parents) if parents else 0,x['y'] or 0,x['id'])
        y=oy
        for x in sorted(group,key=priority):
            k=x['id'];left=ox+col*340
            check(left<=10000 and y<=10000,'layout exceeds coordinate range')
            result.append(dict(id=k,x=left,y=y))
            placed[k]=y
            # Leave room for long pin lists, including counters.
            y+=max(220,60+len(x['ports'])*24)
    return result

def validate(d,ops):
    items=t.nodes(d)
    pins={p['id']:p for p in d['pins']}
    parents={x['id']:p for p in items.values() for x in p['children'] or []}
    changes=[]
    for op in ops:
        info=op.model_dump(exclude_none=True)
        if op.op=='layout':
            coords=positions(d,op.x if op.x!=None else 200,op.y if op.y!=None else 100)
            info.update(positions=coords,previous=[dict(id=k,x=x['x'],y=x['y']) for k,x in items.items()])
        elif op.op=='tune':
            x=items.get(op.target)
            check(x and x['kind'] in (P+'POUTypeUsage',P+'POUTypeUsage.LD') and x['reference'] and x['template']
                  and x['reference']!=x['template'] and sum(z['reference']==x['reference'] for z in items.values())==1,'expected unshared function block')
            old=x['type'];new=op.block or old
            timer=old in ('TON','TOF','TP')
            counter=old in ('CTU','CTD','CTUD')
            edge=old in ('R_TRIG','F_TRIG')
            check((timer and new in ('TON','TOF','TP') or edge and new in ('R_TRIG','F_TRIG') or counter and new==old)
                  and (not op.pt_ms or timer) and (not op.pv or counter),'type or preset incompatible with block')
            info.update(old_type=old,new_type=new)
            if op.pt_ms or op.pv:
                field='pt' if timer else 'pv'
                candidates=[p for p in x['ports'] if p['field']==field and p['free'] and p['port']['name']==field.upper()]
                check(len(candidates)==1,'preset is wired or not a supported literal')
                port=candidates[0]
                info.update(pin=port['port']['id'],previous=port['value'],value=f'T#{op.pt_ms}ms' if timer else str(op.pv))
            check(old!=new or info.get('previous')!=info.get('value'),'unchanged block')
        else:
            x=items.get(op.target)
            check(x and d['language']=='LAD' and op.op in BRANCH,'unknown ladder element')
            parent=parents.get(op.target)
            if op.op=='insert_branch':
                check(parent and parent['kind']==P+'PowerLine' and x['kind'] in (P+'Coil',P+'Contact'),'anchor before a contact or coil')
            else:
                fork=parent if op.op=='remove_arm' else x
                check(fork and fork['kind']==P+'PowerBranch' and 2<=len(fork['children'])<=8 and
                      all(a['kind']==P+'PowerLine' and a['children'] and all(c['kind']==P+'Contact' for c in a['children']) for a in fork['children']),
                      'expected simple parallel arms')
                if op.op=='remove_arm':check(len(fork['children'])>2,'retain at least two arms')
                if op.op=='add_arm':check(len(fork['children'])<8,'maximum eight arms')
                if op.op=='remove_branch':
                    check(parent and any(z!=x and z['kind'] in (P+'Contact',P+'PowerBranch') for z in parent['children']),'cannot empty line')
            for arm in op.branches or []:
                for part in arm:
                    p=pins.get(part.source)
                    check(p and p['access']=='Input' and p['type']=='BOOL' and p['key']!='En','expected local BOOL input')
            info['parent']=parent['id']
            if op.op.startswith('remove'):info['removed']=sorted(t.nodes(dict(nodes=[x])))
        changes.append(info)
    return changes

def verify(before,after,ops,plan):
    # Build the expected snapshot with only enumerated fields changed.
    expected=copy.deepcopy(before)
    a=t.nodes(expected);b=t.nodes(after)
    new=b.keys()-a.keys();deleted=a.keys()-b.keys()
    inserted=set();removed=set();moved=[];tuned=[]
    def arm_check(arm,parts):
        check(arm['kind']==P+'PowerLine' and len(arm['children'])==len(parts),'wrong branch length')
        inserted.add(arm['id'])
        for x,part in zip(arm['children'],parts):
            check(x['kind']==P+'Contact' and x['reference']==x['template']==part['source'] and x['value']==part['mode'],'contact mismatch')
            inserted.add(x['id'])
    for p in plan:
        k=p['target']
        if p['op']=='layout':
            for pos in p['positions']:
                old=a[pos['id']]
                if (old['x'],old['y'])!=(pos['x'],pos['y']):moved.append(old['id'])
                old.update(x=pos['x'],y=pos['y'])
        elif p['op']=='tune':
            old=a[k];tuned.append(k)
            if p['old_type']!=p['new_type']:
                check(k in b and b[k]['template'] and old['template']!=b[k]['template'],'unchanged template')
                old.update(type=p['new_type'],template=b[k]['template'])
            if 'pin' in p:next(port for port in old['ports'] if port['port']['id']==p['pin'])['value']=p['value']
        elif p['op']=='insert_branch':
            parent=p['parent']
            order=a[parent]['children'];i=order.index(a[k])
            fork=b[parent]['children'][i]
            check(fork['kind']==P+'PowerBranch' and len(fork['children'])==len(p['branches']),'parallel branch mismatch')
            inserted.add(fork['id'])
            for arm,parts in zip(fork['children'],p['branches']):arm_check(arm,parts)
            order.insert(i,copy.deepcopy(fork))
        elif p['op']=='add_arm':
            arm=b[k]['children'][-1]
            arm_check(arm,p['branches'][0])
            a[k]['children'].append(copy.deepcopy(arm))
        else:
            removed.update(p['removed'])
            a[p['parent']]['children'].remove(a[k])
    check(new==inserted and deleted==removed,'unexpected structural changes')
    if inserted or removed:
        # Sibling indices can be renumbered. Compare the actual ordered tree instead.
        for k,x in t.nodes(expected).items():
            x['SiblingIndex']=b[k]['SiblingIndex']
        expected['targets']=sorted((set(before['targets'])-removed)|{k for k in inserted if b[k]['kind']==P+'Contact'})
    check(expected==after,'unexpected readback, discarding batch')
    return dict(program_id=before['id'],preserved_nodes=len(a)-len(removed),preserved_wires=len(before['edges']),
                moved=moved,tuned=tuned,added=sorted(inserted),removed=sorted(removed),order_checked=True)
