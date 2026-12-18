"""Standalone schematic preview. The editor layout may differ."""
from html import escape

def render(s,gates,output):
    shapes=[]
    lines=[]
    ink='#14384a'
    blue='#126584'
    red='#a34028'
    def text(x,y,t,anchor='middle',size=13,color=ink,max_w=146):
        t=escape(str(t))
        stretch=f' textLength="{max_w}" lengthAdjust="spacingAndGlyphs"' if len(t)*size*.62>max_w else ''
        shapes.append(f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}" text-anchor="{anchor}"{stretch}>{t}</text>')
    def path(d,color=blue,w=2,arrow=False):
        end=' marker-end="url(#head)"' if arrow else ''
        lines.append(f'<path d="{d}" stroke="{color}" stroke-width="{w}" fill="none"{end}/>')
    if s.blocks:
        # Keep room at left and right for the named connectors.
        W=max(n.x for n in s.blocks)+525
        H=max(max(n.y for n in s.blocks)+186,max(len(s.inputs),len(s.outputs))*56+95)
        ports={}
        for side,names in enumerate((s.inputs,s.outputs)):
            for i,key in enumerate(names):
                x=W-165 if side else 165
                y=88+i*56
                text(x+8 if side else x-8,y+4,key,'start' if side else 'end')
                ports[key]=(x,y)
        for n in s.blocks:
            x=n.x+112
            y=n.y+40
            height=94+max(0,len(gates[n.type])-2)*22
            shapes.append(f'<rect x="{x}" y="{y}" width="132" height="{height}" rx="4" stroke="{blue}" fill="#eef7fa"/>')
            text(x+66,y+17,n.name,size=12,max_w=117)
            text(x+66,y+37,n.type,size=16,color=blue)
            if n.pt_ms:text(x+66,y+82,str(n.pt_ms)+' ms',size=11)
            for i,k in enumerate(gates[n.type]):
                ports[n.name+'.'+k]=(x,y+54+i*22)
                text(x+6,y+58+i*22,k,'start',12)
            if n.pv is not None:text(x+66,y+65,'PV '+str(n.pv),size=11)
            for j,out in enumerate(output[n.type]):
                ports[n.name+'.'+out]=(x+132,y+54+j*22)
                text(x+126,y+58+j*22,out,'end',12)
        for i,wire in enumerate(s.wires):
            x,y=ports[wire.source];a,b=ports[wire.target]
            if a>x:
                m=x+(a-x)*(.38+.08*(i%4))
                d=f'M{x} {y} H{m} V{b} H{a}'
            else:
                m=min(y,b)-62-i%4*4
                d=f'M{x} {y} h12 V{m} H{a-12} V{b} H{a}'
            path(d,arrow=True)
    else:
        unit=166
        def span(p):return max(map(len,p.branches)) if hasattr(p,'branches') else 1
        W=max(sum(span(p) for p in r.parts) for r in s.rungs)*unit+318
        H=85
        def contact(c,x,y):
            path(f'M{x} {y} h70 m0 -12 v24 M{x+95} {y-12} v24 m0 -12 H{x+unit}')
            text(x+82,y-21,c.variable)
            if c.mode=='Inverse':path(f'M{x+66} {y+15} l34 -30',red)
            elif c.mode!='None':text(x+82,y+5,{'Falling':'N','Rising':'P'}[c.mode],color=red)
        for i,r in enumerate(s.rungs,1):
            y=H
            x=56
            text(24,y+5,i,color=blue)
            height=1
            for part in r.parts:
                if hasattr(part,'branches'):
                    n=len(part.branches)
                    height=max(height,n)
                    right=x+unit*span(part)
                    path(f'M{x} {y} v{(n-1)*76} M{right} {y} v{(n-1)*76}')
                    for j,arm in enumerate(part.branches):
                        v=y+76*j
                        for k,c in enumerate(arm):contact(c,x+k*unit,v)
                        path(f'M{x+len(arm)*unit} {v} H{right}')
                    x=right
                else:
                    contact(part,x,y)
                    x+=unit
            cx=W-135
            path(f'M{x} {y} H{cx-17} M{cx+17} {y} H{W-40}')
            path(f'M{cx-10} {y-16} q-14 16 0 32 M{cx+10} {y-16} q14 16 0 32')
            text(cx,y-22,r.coil)
            text(cx,y+5,{'None':'','Set':'S','Reset':'R','Inverse':'/','Falling':'N','Rising':'P'}[r.mode],color=red)
            H+=height*76+18
        path(f'M56 50 V{H-52} M{W-40} 50 V{H-52}',ink,4)
    text(22,26,s.language+'   /   '+s.owner+'   /   '+s.name,'start',15,ink,W-42)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" font-family="Segoe UI, sans-serif" role="img">'
            f'<title>{escape(s.name)}</title><defs><marker id="head" markerWidth="6" markerHeight="6" refX="6" refY="3" orient="auto"><path d="M0 0 L6 3 L0 6Z" fill="{blue}"/></marker></defs>'
            '<rect width="100%" height="100%" fill="white"/>'+''.join(lines+shapes)+'</svg>')
