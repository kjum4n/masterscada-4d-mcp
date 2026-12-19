"""Synthetic tests for project discovery, exports, patches and revision switching."""
from pathlib import Path
from io import BytesIO
from copy import deepcopy
from unittest.mock import patch
import sys,asyncio,os,json,tempfile
from openpyxl import load_workbook
from client import connect
from smoke import verify_tools
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import native_inspect as ni
w,n,store=ni.w,ni.n,ni.store
def reject(fn):
    try:fn()
    except (ni.p.ToolError,ValueError):return
    raise AssertionError('unsafe operation accepted')

def around(i,d,cap):
    edges=[(1,2),(2,3),(3,1),(2,4)]
    return [t for t in edges if (i==t[0] and d!='providers') or (i==t[1] and d!='consumers')][:cap]
assert ni.graph([1],around,'consumers',1,8)['edges']==[dict(provider=1,consumer=2)]
assert ni.graph([1],around,'providers',1,8)['edges']==[dict(provider=3,consumer=1)]
assert len(ni.graph([1],around,'both',6,10)['nodes'])==4
assert ni.graph([1],around,'both',6,2)['limited']
reject(lambda:w.unique([1,1]))
reject(lambda:w.unique([True]))
reject(lambda:ni.Survey(kinds=['invalid']))
reject(lambda:ni.Survey(max_nodes=2000))
s=dict(report=7,name='=TEST',pages=1,variables=[],sources=[dict(name='History',kind='MsArchiveSource',
       columns=[dict(name='Input',kind='MsArchiveBindedColumn',type='Double',link=44)])],
       bands=[dict(name='Rows',source='History',enabled=True,mode='And',filters=[])],
       components=[dict(name='Label',parent='Head',kind='StiText',editable=True,text='Pump [1]'),
       dict(name='Reading',parent='Rows',kind='StiText',editable=False,text='{History.Input}')])
b=deepcopy(s);b['report']=8;b['sources'][0]['columns'][0]['link']=None
set1=[dict(id=7,data=s),dict(id=8,data=b)]
audit=ni.audit(set1)
assert audit['issues']=={'missing_binding':1} and audit['compatible'][0]['reports']==[7,8]
assert ni.audit(set1,44)['reports'][0]['referencing_cells']==['Reading']
assert len(ni.audit(set1,44)['reports'])==1 and not ni.audit(set1,None,'turbine')['reports']
assert w.compare_data(s,b,0,1)['more'] and w.compare_data(s,b,0,100)['sections']==dict(sources=1,report=1)
assert w.propose(set1,'History','X',True)['protected_count']==2
assert w.propose(set1,'pump [1]','Unit',False)['batch']['targets'][1]['edit']['captions']=={'Label':'Unit'}
reject(lambda:w.propose(set1,'Pump','{bad}',True))
reject(lambda:w.propose(set1,'Pump','',True))
sheet=load_workbook(BytesIO(ni.workbook(dict(audit,revision='1'*32)))).worksheets[1]
assert sheet['B2'].value=='=TEST' and sheet['B2'].data_type=='s'
old=store.lab
with tempfile.TemporaryDirectory() as temp:
    lab=Path(temp).resolve();root=lab/'native';root.mkdir();(lab/'jobs').mkdir()
    (lab/'current.txt').write_text('baseline')
    with patch.object(store,'lab',lab),patch.object(n,'root',root):
        rev1,rev2='a'*32,'b'*32
        def make(rev,version,parent):
            folder=root/rev/'Bench';folder.mkdir(parents=True)
            (folder/'info.xml').write_text('<Project><ProjectName>Bench</ProjectName><ProjectGuid>local</ProjectGuid><ProjectVersion>'+str(version)+'</ProjectVersion><StoreTypeName>FirebirdStore</StoreTypeName><TypeName>MasterSCADA.Project.HMI</TypeName><ProjectConfiguration>MasterPLC</ProjectConfiguration></Project>')
            (folder/'Bench.fdb').write_bytes(b'fake')
            return n.publish(rev,[],parent)
        make(rev1,1,None);make(rev2,2,rev1)
        token=w.switch(rev2,rev1)['plan_id']
        reject(lambda:w.switch(rev2,rev1,'stale'))
        path=root/rev1/'Bench'/'Bench.fdb';path.write_bytes(b'bad')
        reject(lambda:w.switch(rev2,rev1,token))
        path.write_bytes(b'fake')
        assert n.head()['revision']==rev2
        with patch.object(os,'replace',side_effect=OSError('simulated')):
            try:w.switch(rev2,rev1,token)
            except OSError:pass
            else:raise AssertionError
        assert n.head()['revision']==rev2 and not list(root.glob('*.tmp'))
        w.switch(rev2,rev1,token)
        assert w.history(rev1,1,True)['children']==[rev2]
        reject(lambda:w.switch(rev2,rev1,token))
        key=ni.remember(dict(revision=rev1,**audit))['snapshot_id']
        assert set(ni.export(rev1,key,'both')['files'])=={'json','xlsx'}
        w.switch(rev1,rev2,w.switch(rev1,rev2)['plan_id'])
        reject(lambda:ni.export(rev1,key,'json'))
        reject(lambda:ni.export(rev2,key,'both'))
        reject(lambda:ni.export(rev2,'unknown','xlsx'))
        edit=w.er.Patch(schema_id=w.er.schema(s),captions={'Label':'B'})
        batch=w.Batch(targets=[w.Target(report=7,edit=edit),w.Target(report=8,edit=edit)])
        with patch.object(w,'bundle',side_effect=ni.p.ToolError('second edit failed')):
            reject(lambda:w.batch(rev2,batch))
        assert n.head()['revision']==rev2 and len(list(root.glob('*/Bench')))==2
async def main():
    async with connect() as (s,c):
        verify_tools((await s.list_tools()).tools)
        await c('native_report_replace_preview',expected_revision='x',reports=[1,1],find='A',replace='B',error='duplicate or invalid')
        await c('native_project_scan',expected_revision='x',query={'text':'x'},error='distinct categories')
        await c('native_snapshot_export',expected_revision='x',snapshot_id='x',error='run the query again')
asyncio.run(main())
print('PASS workspace discovery, trace, audit, formula safety, replacement, rollback, failed writes and stdio')
