"""Directed traces over the exported Examples inventory. UI elements are endpoints."""
from collections import Counter, defaultdict, deque
from mcp.server.mcpserver.exceptions import ToolError

KINDS={'command':('element','parameter'),'binding':('parameter','element'),
       'read_value':('parameter','parameter')}
BUTTONS={'Кнопка':'momentary','Кнопка с фиксацией':'toggle'}


def selector(item_id,path):
    if (item_id is None)==(path is None):
        raise ToolError('Specify exactly one of item_id or path')
    if item_id is not None and item_id<1:
        raise ToolError('Expected a positive item ID')
    if path is not None and (not 1<=len(path)<=40 or any(
        not s.strip() or len(s)>256 or s in ('.','..') or any(ch in s for ch in '/\\:\x00') for s in path)):
        raise ToolError('Expected exact item names below Objects')


class Graph:
    def __init__(self,data):
        self.items={item['id']:item for item in data['items']}
        if len(self.items)!=len(data['items']):
            raise ToolError('Ambiguous inventory IDs')
        self.children=defaultdict(list)
        self.incoming=defaultdict(list)
        self.outgoing=defaultdict(list)
        for i,node in self.items.items():
            self.children[node.get('parent_id')].append(i)
        self.edges=data['connections']
        if len(self.edges)>100000:
            raise ToolError('Connection count exceeds 100000')
        for index,edge in enumerate(self.edges):
            src,dst=edge['source'],edge['target']
            a,b=self.items.get(src['id']),self.items.get(dst['id'])
            if not a or not b or a['path']!=src['path'] or b['path']!=dst['path']:
                raise ToolError('Unresolved trace endpoint')
            if KINDS.get(edge['kind'])!=(a['kind'],b['kind']):
                raise ToolError('Unexpected trace endpoint types')
            self.incoming[b['id']].append(index)
            self.outgoing[a['id']].append(index)

    def resolve(self,item_id,path,kinds):
        selector(item_id,path)
        if item_id is not None:
            item=self.items.get(item_id)
        else:
            found=[n for n in self.items.values() if n['path']==path and n['kind'] in kinds]
            if len(found)>1:
                raise ToolError('Ambiguous path. Use item_id.')
            item=found[0] if found else None
        if not item or item['kind'] not in kinds:
            raise ToolError('Expected a stored '+' or '.join(sorted(kinds))+' in this revision')
        return item['id']

    def node(self,i):
        node=self.items[i]
        info={k:node[k] for k in ('id','path','kind','template','data_type','text') if k in node}
        if node['kind']=='element':
            parent=self.items.get(node.get('parent_id'))
            if not parent or parent['kind']!='screen':
                raise ToolError('Element has no resolved screen')
            info.update(screen_id=parent['id'],screen_path=parent['path'])
        return info

    def endpoint(self,pin):
        return dict(self.node(pin['id']),**{k:pin[k] for k in ('pin_id','property') if k in pin})

    def describe(self,index):
        edge=self.edges[index]
        a,b=self.endpoint(edge['source']),self.endpoint(edge['target'])
        row=dict(id=edge['id'],kind=edge['kind'],source=a,target=b)
        if edge['kind']=='command' and a.get('property')=='Designer.Layout.IsChecked':
            row['button_action']=BUTTONS.get(a.get('template'))
        return row

    def screen(self,root,connected_only):
        nodes=[i for i in self.children.get(root,()) if self.items[i]['kind']=='element']
        if any(type(self.items[i].get('z')) not in (int,float) for i in nodes):
            raise ToolError('Invalid drawing order')
        nodes.sort(key=lambda i:(self.items[i]['z'],i))
        bindings=commands=linked=0
        visible=[]
        for number,i in enumerate(nodes,1):
            inputs=len(self.incoming.get(i,()))
            outputs=len(self.outgoing.get(i,()))
            if inputs+outputs>32:raise ToolError('Over 32 flows on one graphic. Use demo_trace.')
            bindings+=inputs
            commands+=outputs
            if inputs or outputs:linked+=1
            elif connected_only:continue
            visible.append((number,i))
        return dict(elements=len(nodes),connected=linked,bindings=bindings,commands=commands),visible

    def graphic(self,number,i):
        return dict(number=number,element=self.items[i],
                    bindings=[self.describe(j) for j in self.incoming.get(i,())],
                    commands=[self.describe(j) for j in self.outgoing.get(i,())])

    def totals(self,indices):
        by_kind=Counter(self.edges[i]['kind'] for i in indices)
        return dict(connections=len(indices),by_kind={k:by_kind[k] for k in KINDS})

    def cycle(self,indices):
        # Only ReadValue can be traversed through both ends. A shared graphic
        # cannot bridge independent input and button output properties.
        adj=defaultdict(list)
        indegree=Counter()
        for i in indices:
            edge=self.edges[i]
            if edge['kind']!='read_value':continue
            a,b=edge['source']['id'],edge['target']['id']
            adj[a].append(b)
            indegree.setdefault(a,0)
            indegree[b]+=1
        queue=deque(i for i,v in indegree.items() if v==0)
        removed=0
        while queue:
            removed+=1
            for j in adj[queue.popleft()]:
                indegree[j]-=1
                if not indegree[j]:queue.append(j)
        return removed!=len(indegree)

    def trace(self,root,direction,max_depth):
        if not 1<=max_depth<=32:raise ToolError('Use max_depth 1..32')
        found=defaultdict(list)
        limited=set()
        reached={root}
        for mode,links,other in [('incoming',self.incoming,'source'),('outgoing',self.outgoing,'target')]:
            if direction not in ('both',mode):continue
            queue=deque([(root,[root])])
            seen={root}
            while queue:
                node,route=queue.popleft()
                if len(route)>max_depth:
                    if links.get(node):limited.add(mode)
                    continue
                for i in links.get(node,()):
                    peer=self.edges[i][other]['id']
                    reached.add(peer)
                    # Keep route_ids in the true direction of value flow in both searches.
                    ids=route+[peer]
                    found[i].append(dict(direction=mode,depth=len(route),
                                         route_ids=ids if mode=='outgoing' else ids[::-1]))
                    if peer in seen or self.items[peer]['kind']=='element':continue
                    seen.add(peer)
                    queue.append((peer,ids))
        order=sorted(found,key=lambda i:(min(step['depth'] for step in found[i]),i))
        summary=dict(**self.totals(order),nodes=len(reached),cycle_detected=self.cycle(order),
                     depth_limited=bool(limited),limited_directions=sorted(limited))
        return summary,order,found

    def equipment(self,root):
        # Follow explicit ownership, stopping at nested objects and instances.
        stack=[root]
        seen=set()
        params=set()
        while stack:
            parent=stack.pop()
            if parent in seen:raise ToolError('Cycle in equipment ownership')
            seen.add(parent)
            for child in self.children[parent]:
                kind=self.items[child]['kind']
                if kind=='group':stack.append(child)
                elif kind=='parameter':params.add(child)
        indices=set()
        used=set()
        screens=set()
        for i in params:
            for links in (self.incoming,self.outgoing):
                if links.get(i):
                    indices.update(links[i])
                    used.add(i)
        for i in indices:
            edge=self.edges[i]
            for end in ('source','target'):
                node=self.items[edge[end]['id']]
                if node['kind']=='element':screens.add(node['parent_id'])
        summary=dict(**self.totals(indices),parameters=len(params),connected_parameters=len(used),
                     without_recorded_connections=len(params-used),screens=len(screens))
        return summary,sorted(indices),sorted(params,key=lambda i:(self.items[i]['path'],i))

    def parameter(self,i):
        incoming=self.incoming.get(i,[])
        outgoing=self.outgoing.get(i,[])
        return dict(**self.node(i),incoming=len(incoming),outgoing=len(outgoing),
                    by_kind=self.totals(set(incoming)|set(outgoing))['by_kind'])
