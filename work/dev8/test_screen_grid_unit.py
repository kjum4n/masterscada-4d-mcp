from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import native_design as d
def widget(i,x,y,w,h):
    return dict(id=i,kind='graphic',scope='project',path=[i,10,1],editable=['x','y'],
                values=dict(x=x,y=y,width=w,height=h))
screen=dict(id=1,kind='screen',values=dict(width=200,height=100))
a=widget(2,10,5,20,10)
b=widget(3,35,5,12,20)
c=widget(4,10,32,30,15)
def grid(*neighbors,x=10,columns=2):
    return d.grid_preview([screen,a,b,c,*neighbors],{5},3,columns,x,5,5,7)
out=grid()
assert not out['blocked'] and out['changed']==1 and out['positions'][1]==dict(id=3,x=45,y=5)
assert out['batch']['items']==[dict(id=3,kind='graphic',fields={'x':45})]
blocked=grid(widget(5,50,3,50,20))
assert blocked['blocked'] and blocked['batch'] is None and blocked['review']['counts']=={'command_overlap':1}
assert grid(x=180)['blocked']
assert grid(columns=1)['positions'][2]['y']==49
assert b['values']['x']==35
for args in [dict(columns=4),dict(x=-1),dict(columns=0)]:
    try:grid(**args)
    except d.p.ToolError:pass
    else:raise AssertionError(args)
b['editable']=[]
try:grid()
except d.p.ToolError:pass
else:raise AssertionError('locked field')
print('PASS grid widths, row heights, stationary command, clipping and locked coordinate')
