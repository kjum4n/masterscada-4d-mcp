"""Synthetic diagnostics, with no project or live controller access."""
from synthetic import write_test_info
import copy,sys,tempfile,shutil
from pathlib import Path
from unittest.mock import patch
from test_store import rejects
from outputs import demo_lint as l,demo_store as s


def fixture():
    def node(i,kind,parent,path,**kwargs):
        return dict(id=i,kind=kind,parent_id=parent,name=path[-1],path=path,**kwargs)
    station=['Узел']
    win=station+['Экран']
    pump=station+['Насос']
    def element(i,name,t):
        # Same bounds are intentional. Different layers may occupy the same area.
        return node(i,'element',2,win+[name],template=t,x=0,y=0,width=100,height=60,z=i)
    rows=[node(1,'object',None,station),node(2,'screen',1,win,width=100,height=60,startup=True),
          element(3,'Пуск','Кнопка'),element(4,'Работа','Овал'),
          node(5,'instance',1,pump,template='Насос'),node(6,'parameter',5,pump+['Пуск'],data_type='BOOL'),
          node(7,'parameter',5,pump+['УпрВыход'],data_type='BOOL')]
    edges=[dict(id=8,kind='command',source=dict(id=3,property=l.CHECKED),target=dict(id=6)),
           dict(id=9,kind='binding',source=dict(id=7),target=dict(id=4,property=l.VISIBLE))]
    return dict(items=rows,connections=edges,_hmi=dict(startup_targets=[2],owners={8:2,9:2},main_id=72104))


def unit():
    base=fixture()
    assert l.analyze(base)['summary']['total']==0
    assert l.analyze(dict(items=[],connections=[]))['summary']['total']==0
    with rejects('Unknown screen'):l.analyze(base,3)
    expected=set()
    def check(data,code,level='error',count=1):
        shadow=copy.deepcopy(data)
        report=l.analyze(data)
        assert data==shadow and l.analyze(data)==report
        rows=[r for r in report['issues'] if r['code']==code]
        assert len(rows)==count and all(r['severity']==level for r in rows),(code,report)
        assert all(r['recommendation'] and r['item_id'] for r in rows)
        assert report['summary']['by_code'][code]==count
        expected.add(code)
        if level=='error':
            with rejects('HMI check'):l.enforce(report,'errors')
        with rejects('HMI check'):l.enforce(report,'warnings')
        l.enforce(report,'off')
        return report

    for i,fields,code in [
        (2,dict(height=0),'SCREEN_SIZE'),(2,dict(width=None),'SCREEN_SIZE_UNKNOWN'),
        (4,dict(height=None),'ELEMENT_SIZE_UNKNOWN'),(3,dict(width=-1),'ELEMENT_SIZE'),
        (3,dict(x=-1),'OUT_OF_BOUNDS'),(4,dict(y=1),'OUT_OF_BOUNDS'),
        (4,dict(z=3),'DUPLICATE_Z'),(4,dict(z=None),'Z_UNKNOWN'),
        (4,dict(x=None),'POSITION_UNKNOWN'),(4,dict(template=None),'TEMPLATE_UNRESOLVED'),
        (6,dict(data_type='INT'),'COMMAND_TYPE'),(6,dict(name='Сброс'),'COMMAND_TARGET'),
        (6,dict(parent_id=1),'COMMAND_INSTANCE'),(7,dict(data_type='REAL'),'VISIBILITY_TYPE'),
        (3,dict(template='Овал'),'COMMAND_ELEMENT'),(3,dict(template=l.TOGGLE),'BUTTON_KIND'),
        (5,dict(parent_id=90),'COMMAND_SCOPE'),(5,dict(template=None),'EQUIPMENT_UNKNOWN'),
        (7,dict(data_type=None),'TYPE_UNKNOWN'),(3,dict(parent_id=99),'ELEMENT_OWNER')]:
        data=fixture()
        data['items'][i-1].update(**fields)
        warning=code in ('SCREEN_SIZE_UNKNOWN','ELEMENT_SIZE_UNKNOWN','TYPE_UNKNOWN','Z_UNKNOWN','POSITION_UNKNOWN','DUPLICATE_Z','EQUIPMENT_UNKNOWN','TEMPLATE_UNRESOLVED')
        report=check(data,code,'warning' if warning else 'error')
        if code=='TYPE_UNKNOWN':
            assert 'VISIBILITY_TYPE' not in report['summary']['by_code']
            l.enforce(report,'errors')
    data=fixture()
    data['connections'].pop(0)
    r=check(data,'BUTTON_UNBOUND','warning')
    assert r['issues'][0]['path']==['Узел','Экран','Пуск']
    l.enforce(r,'errors')
    for targets,code in [([], 'STARTUP_UNSET'),([2,2],'STARTUP_MULTIPLE'),([95],'STARTUP_UNRESOLVED')]:
        data=fixture()
        data['_hmi']['startup_targets']=targets
        data['items'][1]['startup']=2 in targets
        check(data,code,'warning' if not targets else 'error')
    data=fixture()
    data['items'][1]['startup']=False
    check(data,'STARTUP_MISMATCH')
    data=fixture()
    data['_hmi']['invalid']=[dict(id=8,incoming=0,outgoing=1)]
    check(data,'CONNECTION_ARITY')
    data=fixture()
    data['_hmi']['owners'][9]=91
    check(data,'CONNECTION_OWNER')
    for i,side,fields,code in [
        (1,'target',dict(id=999),'ELEMENT_UNRESOLVED'),(0,'target',dict(id=999),'SIGNAL_UNRESOLVED'),
        (1,'target',dict(property=l.TEXT),'TEXT_TARGET'),(0,'source',dict(property=l.VISIBLE),'COMMAND_PROPERTY'),
        (1,'target',dict(property=None),'PROPERTY_UNKNOWN'),(1,'target',dict(property='Other'),'BINDING_PROPERTY')]:
        data=fixture()
        data['connections'][i][side].update(**fields)
        check(data,code,'warning' if code in ('PROPERTY_UNKNOWN','BINDING_PROPERTY') else 'error')
    data=fixture()
    data['items'][3]['template']='Текст'
    data['connections'][1]['target']['property']=l.TEXT
    data['items'][6]['data_type']='Mode'
    check(data,'MODE_PATH')
    data['items'][6]['path'][-1:]=['Состояния','Режим']
    assert l.analyze(data)['summary']['total']==0
    data['items'][6]['data_type']='Motor'
    check(data,'TEXT_TYPE')
    data=fixture()
    data['connections'].append(dict(data['connections'][1],id=10))
    check(data,'INPUT_MULTIPLE')
    data=fixture()
    data['connections'].append(dict(data['connections'][0],id=11))
    check(data,'BUTTON_MULTIPLE')
    check(data,'COMMAND_CONFLICT',count=2)
    data=fixture()
    data['connections'].append(dict(id=None,kind='read_value',source=dict(id=7),target=dict(id=6)))
    check(data,'COMMAND_CONFLICT')
    data=fixture()
    data['items'].append(dict(data['items'][1],id=12,startup=False,path=['Узел','Другое']))
    data['items'].append(dict(data['items'][2],id=13,parent_id=12,path=['Узел','Другое','Пуск']))
    data['connections'].append(dict(id=14,kind='command',source=dict(id=13,property=l.CHECKED),target=dict(id=6)))
    assert l.analyze(data,2)['summary']['by_code']=={'COMMAND_CONFLICT':1}
    assert l.analyze(data,12)['summary']['by_code']=={'COMMAND_CONFLICT':1}
    data=fixture()
    data['items'].extend(dict(data['items'][2],id=100+i,z=100+i) for i in range(29))
    report=l.preview(l.analyze(data))
    assert report['truncated'] and len(report['sample'])==25 and report['summary']['warnings']==29
    print('PASS:',len(expected),'diagnostic codes, layering, cross-window conflict, filters, limits and guard')


def changed_snapshot():
    original=s.lab
    with tempfile.TemporaryDirectory(dir=original.parent) as tmp,patch.object(s,'lab',Path(tmp)):
        lab=s.lab
        (lab/'jobs').mkdir()
        folder=lab/'baseline'
        (folder/'Queries').mkdir(parents=True)
        write_test_info(folder/'info.xml')
        (folder/'Examples.fdb').write_bytes(b'synthetic')
        s.write_new(lab/'baseline.sha256',s.digest(folder))
        s.write_new(lab/'current.txt','baseline')
        with s.editor_lock():
            rev,src,base=s.require_current('baseline')
            with s.stage_from(src,base['sha256']) as stage:
                snapshot=s.digest(stage/'Examples')
                (stage/'Examples'/'Examples.fdb').write_bytes(b'changed after verification')
                with rejects('Verified snapshot changed'):
                    s.publish(stage,base,'apply',verified_hash=snapshot)
            assert s.require_current('baseline')[-1]==base and not list((lab/'jobs').iterdir())
    print('PASS: simulated change after verification did not switch the active revision')


if __name__=='__main__':
    unit()
    changed_snapshot()
    print('PASS')
