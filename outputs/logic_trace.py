"""Offline path evidence for the same bounded networks as native_logic_vectors."""
from html import escape
if __package__:from . import native_vectors as vectors
else:import native_vectors as vectors
check=vectors.check

def explain(graph,inputs,previous,svg=False):
    table=vectors.vectors(graph)[0]
    pins=table['input_pins']
    out=table['output_pin']
    names={x['id']:x['alias'] for x in pins}
    check(set(inputs)==set(names.values()) and all(type(x) is bool for x in inputs.values()),'supply each input alias from native_logic_vectors exactly once')
    check((previous is not None)==table['feedback'],'previous is required only for self-hold')
    row=next(x for x in table['vectors'] if x['inputs']==inputs and x['previous']==previous)
    labels={x['alias']:x['name'] for x in pins+[out]}
    steps=[]
    if table['language']=='LAD':
        spec=vectors.ladder(graph,names,out['id'])[0]
        rung=spec.rungs[0]
        power=True
        for i,part in enumerate(rung.parts,1):
            arms=part.branches if hasattr(part,'branches') else [[part]]
            states=[]
            for j,arm in enumerate(arms,1):
                state=power
                for k,c in enumerate(arm,1):
                    value=previous if c.variable=='OutputQ' else inputs[c.variable]
                    closed=value^(c.mode=='Inverse')
                    steps.append(dict(kind='contact',position=[i,j,k],parallel=len(arms)>1,alias=c.variable,
                                      value=value,inverted=c.mode=='Inverse',closed=closed,incoming=state,result=state and closed))
                    state=state and closed
                states.append(state)
            power=any(states)
            if len(arms)>1:steps.append(dict(kind='merge',part=i,branches=states,result=power))
        result=power^(rung.mode=='Inverse')
        steps.append(dict(kind='coil',alias=out['alias'],incoming=power,inverted=rung.mode=='Inverse',result=result))
    else:
        spec=vectors.gates(graph,names,out['id'])[0]
        wires={w.target:w.source for w in spec.wires}
        blocks={x.name:x for x in spec.blocks}
        cache=dict(inputs)
        def evaluate(src):
            if src in cache:return cache[src]
            name=src.split('.')[0]
            block=blocks[name]
            operands=[]
            for pin in vectors.n.dg.GATES[block.type]:
                parent=wires[name+'.'+pin]
                operands.append(dict(port=pin,source=parent,value=evaluate(parent)))
            bits=[x['value'] for x in operands]
            answer={'AND':all(bits),'OR':any(bits),'NOT':not bits[0],'XOR':sum(bits)==1}[block.type]
            steps.append(dict(kind='gate',name=name,operation=block.type,operands=operands,result=answer))
            cache[src]=answer
            return answer
        src=wires['OutputQ']
        result=evaluate(src)
        steps.append(dict(kind='output',alias=out['alias'],source=src,result=result))
    check(len(steps)<=128,'at most 128 trace steps')
    check(result is row['expected'],'trace disagrees with transition table')
    proof=dict(language=table['language'],inputs=inputs,previous=previous,output=out,result=result,steps=steps,
               pins=pins,check_scan=row['check_scan'],prepare_scan=row['prepare_scan'],
               scope='One table row on a local BOOL network. No observed values or controller timing. Gate numbers follow the order in native_read.')
    if svg:proof['svg']=draw(proof,labels)
    return proof

def draw(proof,labels):
    steps=proof['steps']
    height=174+len(steps)*54
    body=[]
    def box(x,y,w,h,fill,r=5):
        body.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}" rx="{r}"/>')
    def text(x,y,value,size=15,color='#183448',strong=False):
        clean=''.join(c if c.isprintable() else ' ' for c in str(value))
        body.append(f'<text x="{x}" y="{y}" fill="{color}" font-weight="{700 if strong else 400}" font-size="{size}">{escape(clean)}</text>')
    def name(alias):
        raw=labels.get(alias) or alias
        return raw[:20]+'…' if len(raw)>21 else raw
    def bit(x,y,value):
        box(x,y,66,29,'#10725F' if value else '#E2E9EE')
        text(x+10,y+20,'TRUE' if value else 'FALSE',14,'white' if value else '#33485A',True)
    box(0,0,980,height,'#F2F6F8',0)
    box(0,0,980,70,'#183448',0)
    text(24,29,proof['language']+'   /   Проверка логики',20,'white',True)
    text(24,53,'Расчёт по заданным входам. Состояние оборудования не опрашивается.',14,'#CDE2EE')
    bit(888,20,proof['result'])
    text(24,97,'Шаг',14)
    text(140,97,'Элемент',14)
    text(410,97,'Условия',14)
    text(887,97,'Выход',14)
    for i,r in enumerate(steps):
        y=108+i*54
        box(14,y,952,50,'white')
        kind=r['kind']
        step=str(i+1)
        if kind=='contact':
            part,branch,index=r['position']
            step=f'{part}.{branch}.{index}' if r['parallel'] else str(part)
            label=('NOT  ' if r['inverted'] else '')+name(r['alias'])
            source='Q пред.' if r['alias']=='OutputQ' else r['alias']
            conditions=f"{source} = {int(r['value'])}   ·   "+('Замкнут' if r['closed'] else 'Разомкнут')+f"   ·   Вход линии = {int(r['incoming'])}"
        elif kind=='merge':
            step=str(r['part'])+'  OR'
            label='Слияние ветвей'
            conditions='  |  '.join(str(int(x)) for x in r['branches'])
        elif kind=='gate':
            label=r['name']+'   /   '+r['operation']
            conditions='   ·   '.join(f"{p['port']}  {p['source']} = {int(p['value'])}" for p in r['operands'])
        else:
            step='Q'
            label=name(r['alias'])
            conditions=(('Инверсная катушка' if r['inverted'] else 'Катушка')+f"   ·   Вход линии = {int(r['incoming'])}"
                        if kind=='coil' else 'Источник   '+r['source'])
        text(26,y+31,step,15,'#446278')
        text(140,y+31,label,15,strong=True)
        text(410,y+31,conditions,15)
        bit(888,y+10,r['result'])
    for i,pin in enumerate(proof['pins']):
        alias=pin['alias']
        x=24+i*190
        text(x,height-42,alias+' = '+str(int(proof['inputs'][alias])),13,'#146253',True)
        text(x,height-21,name(alias),12)
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 980 {height}" font-family="Arial, sans-serif" role="img"><title>BOOL</title>'+''.join(body)+'</svg>'
