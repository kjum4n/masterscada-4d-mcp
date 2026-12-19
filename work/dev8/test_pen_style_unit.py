from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import pen_preview as p
rev='a'*32
def snap(trend,pens):
    return p.Snapshot(revision=rev,trend=trend,items=[dict(id=i,kind='pen',scope='project',path=[i,4,5,trend],
         values=dict(thickness=i,color='#FF333333' if i==1 else '#FF000000',visible=True,source_id=30+i),
         editable=['color','thickness'],locked=[]) for i in pens])
a,b=snap(8,[1]),snap(9,[2,3])
proposal=p.copy_style(rev,a,b,1,[2,3],['thickness','color'])
assert proposal['valid'] and len(proposal['changes'])==4 and not proposal['confirmations']
assert all('source_id' not in item['fields'] for item in proposal['batch']['items'])
assert any(r['code']=='same_visible_color' for r in proposal['warnings'])
for fields,targets in [(['source_id'],[2]),(['thickness'],[1]),(['thickness'],[2,2]),(['unit'],[2]),(['max_y'],[2])]:
    try:p.copy_style(rev,a,b,1,targets,fields)
    except p.d.p.ToolError:pass
    else:raise AssertionError('unsafe template setting')
b.items[1].locked=['color']
assert p.copy_style(rev,a,b,1,[2,3],['color'])['batch'] is None
a.items[0].locked=['color']
try:p.copy_style(rev,a,b,1,[2],['color'])
except p.d.p.ToolError:pass
else:raise AssertionError('locked source')
print('PASS two trend snapshots, color warnings, retained IDs, locked source and targets')
