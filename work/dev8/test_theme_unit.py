from pathlib import Path
from pydantic import ValidationError
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import pen_preview as p
def snap(trend,ids):
    return p.Snapshot(revision='a'*32,trend=trend,items=[
        dict(id=i,kind='pen',scope='project',path=[i,10,11,trend],
             values=dict(color='#FF332211' if i==1 else '#FF112233',visible=True,thickness=i,source_id=20+i),
             locked=[],editable=['color','thickness']) for i in ids])
def bind(i,r):return p.PenRole(pen=i,role=r)
def proposal(s,b,fields=None,theme=None):return p.theme_proposal(s,b,fields,theme)
src,dest=snap(15,[1,2]),snap(16,[3,4,5])
origin=[bind(1,'Основной'),bind(2,'Резерв')]
target=[bind(4,'Резерв'),bind(3,'Основной')]
raw=proposal(src,origin,['color','thickness'])['theme']
assert raw==[dict(role='Основной',style=dict(color='#FF332211',thickness=1)),dict(role='Резерв',style=dict(color='#FF112233',thickness=2))]
theme=[p.ThemeItem(**row) for row in raw]
plan=proposal(dest,target,theme=theme)
assert plan['valid'] and len(plan['changes'])==3
assert {row['id']:row['fields']['thickness'] for row in plan['batch']['items']}=={3:1,4:2}
assert not plan['confirmations'] and 'source_id' not in str(plan)
assert not proposal(src,origin,theme=theme)['batch']
dest.items[2].values['color']='#FF332211'
assert proposal(dest,target,theme=theme)['warnings'][0]['code']=='same_visible_color'
dest.items[1].locked=['thickness']
blocked=proposal(dest,target,theme=theme)
assert not blocked['valid'] and not blocked['batch'] and not blocked['changes']
for test in [lambda:proposal(src,origin,['source_id']),lambda:proposal(src,origin,[],theme),
             lambda:proposal(dest,target,['thickness']),lambda:proposal(src,target,theme=theme),
             lambda:proposal(src,origin,theme=theme[:1]),lambda:proposal(src,origin,theme=theme[:1]*2),
             lambda:proposal(src,[bind(1,'R'),bind(2,'r')],['color']),lambda:proposal(src,origin,None,None),
             lambda:p.ThemeItem(role='X',style=dict(source_id=1)),lambda:bind(1,'A/B')]:
    try:test()
    except (ValidationError,p.d.p.ToolError):pass
    else:raise AssertionError('unsafe theme')
print('PASS portable styles, role order, field allowlist, locked target, no-op, color clash and mixed roles')