import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import native_inspect as n
row=dict(source_scope="project",action=1,source=2,event=3,parameter=4,connection=5,target=6,event_type='MasterSCADA.View.MouseEvent',
         source_type='MasterSCADA.View.ViewUsage',target_type='MasterSCADA.View.ViewDeclarationUsage')
rule=n.PopupExpected(action=1,source=2,target=6)
def check(*rows):return n.popup_summary(rows,[rule],None,None,0,1)
assert check(row)['expectations_met']
assert check()['checks'][0]['result']=='missing_action'
assert check(row,row)['items'][0]==dict(action=1,alternatives=2,status='ambiguous')
for patch,result in [(dict(source=None),'missing_owner'),(dict(event_type='other'),'unsupported_event'),
                     (dict(source_type='other'),'unsupported_source'),(dict(target_type='other'),'unsupported_target'),
                     (dict(parameter=None),'missing_window_parameter'),(dict(connection=None),'unresolved_target'),
                     (dict(target=2),'self_reference'),(dict(target=7),'wrong_target'),(dict(source=9),'wrong_source')]:
    test=check(dict(row,**patch))
    assert not test['expectations_met'] and test['checks'][0]['result']==result
rows=[row,dict(row,action=2,source=9)]
assert check(*rows)['more']
assert n.popup_summary(rows,[rule],9,None,0,1)['expectations_met']
assert n.popup_summary(rows,[],None,6,1,1)['items'][0]['action']==2
assert n.popup_summary(rows,[],None,9,0,1)['expectations_met'] is None
assert n.popup_inventory(lambda *_:[])==[]
tree={1:[('View',2)],2:[('MasterSCADA.Objects',3)],3:[('MasterSCADA.HMI.RootItem',None)]}
def scope():return n.popup_scope(1,lambda i:tree.get(i,[]))
assert scope()=='project'
for kind,label in [('MasterSCADA.HMI.ExternalLibrary','external_library'),('MasterSCADA.ProjectLibrary','project_library')]:
    tree[3]=[(kind,4)]
    assert scope()==label
for options in [[],[('loop',1)],[('dupe',4),('dupe',5)],[('other',4)]]:
    tree[3]=options
    assert scope()=='unknown'
mixed=[row,dict(row,source_scope='external_library')]
result=n.popup_summary(mixed,[rule],None,None,0,1,'project')
assert result['scope_counts']=={'mixed':1} and not result['expectations_met']
assert not n.popup_summary([row],[],None,None,0,1,'external_library')['selected']
print('PASS stored popup routes, wrong owner/target, ambiguous actions, missing links, filters and pages')
