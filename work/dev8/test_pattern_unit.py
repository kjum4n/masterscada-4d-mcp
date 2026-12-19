from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import native_design as d
from native_inspect import WidgetPair
source=dict(id=2,kind='graphic',scope='project',template='Circle',path=[2,12,1],
            values=dict(x=10,y=10,width=40,height=20,text='A'),editable=['x','y','width','height'])
target=dict(source,id=3,path=[3,12,1],values=dict(x=90,y=10,width=25,height=20,text='B'))
screen=dict(id=1,kind='screen',values=dict(width=150,height=90))
def run(dx=80,dy=0,size=False,item=target):
    return d.pattern_preview([screen,source,item],{3},[WidgetPair(template=2,candidate=3)],dx,dy,size)
assert not run()['blocked'] and not run()['batch']
assert run(size=True)['batch']['items'][0]['fields']==dict(width=40)
assert run(dy=5)['batch']['items'][0]['fields']==dict(y=15)
assert run(dx=102,size=True)['blocked']
assert run(dx=0)['blocked'] and not run(dx=0)['batch']
for overrides in [dict(editable=[]),dict(template='Button'),dict(path=[3,2,99])]:
    try:run(dy=5,item=dict(target,**overrides))
    except d.p.ToolError:pass
    else:raise AssertionError(overrides)
assert source['values']['text']=='A' and target['values']['text']=='B'
print('PASS template translation without content changes, size opt-in, clipping, command collision and locked targets')
