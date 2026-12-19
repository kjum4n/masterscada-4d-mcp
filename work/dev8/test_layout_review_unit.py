import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import native_design as d
def widget(i,x,y=20,w=20,h=10):
    return dict(id=i,path=[i,10,1],kind='graphic',editable=['x','y','width','height'],values=dict(x=x,y=y,width=w,height=h))
def edit(i,**values):
    return d.Batch(items=[d.Edit(id=i,kind='screen' if i==1 else 'graphic',fields=values)])
screen=dict(id=1,kind='screen',values=dict(width=100,height=50),editable=['width','height'])
first=widget(2,0)
second=widget(3,20)
def review(batch=None):
    return d.layout_review([screen,first,second],{2},batch)
assert review()['clear']
r=review(edit(2,x=1))
assert not r['clear'] and r['counts']=={'command_overlap':1} and r['status_counts']=={'new':1}
assert r['findings'][0]['width']==1 and r['findings'][0]['area']==10
assert review(edit(3,x=81))['findings'][0]['overflow']==dict(right=1)
assert review(edit(1,height=29))['counts']==dict(outside_screen=2)
assert review(edit(3,x=-10,y=-12))['findings'][0]['overflow']==dict(left=10,top=12)
assert first['values']['x']==0 and screen['values']['height']==50
rows=[screen,first,widget(3,12)]
assert d.layout_review(rows,set(),edit(3,x=15))['status_counts']==dict(changed=1)
resolved=d.layout_review(rows,set(),edit(3,x=20))
assert resolved['clear'] and resolved['resolved_count']==1 and resolved['resolved'][0]['issue']=='overlap'
assert d.layout_review([screen,widget(4,None)],set())['counts']==dict(unknown_geometry=1)
many=d.layout_review([screen]+[widget(i,2) for i in range(2,49)],set())
assert len(many['findings'])==100 and many['truncated'] and many['counts']==dict(overlap=1081)
for batch in [edit(4,x=0),edit(3,text='change'),edit(3,width=0)]:
    try:review(batch)
    except d.p.ToolError:pass
    else:raise AssertionError('unexpected proposal')
try:d.layout_review([screen,dict(first,path=[2,11,5])],set())
except d.p.ToolError:pass
else:raise AssertionError('wrong screen')
print('PASS command overlaps, clipping, stationary neighbors, container check, changed and resolved geometry')
