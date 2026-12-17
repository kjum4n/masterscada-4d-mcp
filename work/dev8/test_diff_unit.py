"""Synthetic checks of identity, direction, filters, report escaping and receipt validation."""
from synthetic import write_test_info
from pathlib import Path
import sys,copy,json,tempfile,shutil,asyncio
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from outputs import demo_diff as d,demo_store as s
from compare_demo import render,content_id,collect
from test_store import rejects


def sample(offset):
    def parameter(i,name):
        return dict(kind='parameter',id=offset+i,parent_id=offset,definition_id=offset+100,
                    data_type_id=offset+200,name=name,path=['А',name],initial_value='True',data_type='BOOL')
    a,b,c=[parameter(i+1,n) for i,n in enumerate(['Вход','Выход','Контроль'])]
    def endpoint(node):
        return dict(id=node['id'],path=node['path'])
    return dict(items=[a,b,c],connections=[dict(id=offset+10,kind='read_value',source=endpoint(a),target=endpoint(b))])


def compare():
    left=sample(0)
    right=sample(100)
    right['items'].reverse()
    assert d.compare(left,right)==[]
    right['items'][0].update(initial_value='0',data_type='INT')
    edge=right['connections'][0]
    edge['source'],edge['target']=edge['target'],edge['source']
    changes=d.compare(left,right)
    assert len(changes)==3 and changes[0]['fields']==['data_type','initial_value']
    assert {c['action'] for c in changes}==set(d.ACTIONS)
    assert len(list(d.select(changes,'connections','all',['а','вход'])))==2
    assert not list(d.select(changes,'items','modified',['А','Выход']))
    assert d.summarize(changes)['content_id']==content_id(changes)
    different=sample(1)
    different['connections'][0]['target']['property']='Designer.Font.Text'
    assert len(d.compare(left,different))==2
    for section,msg in [('items','Ambiguous'),('connections','Duplicate')]:
        dup=copy.deepcopy(left)
        dup[section].append(dup[section][0])
        with rejects(msg):d.compare(left,dup)
    bad=sample(0)
    bad['connections'][0]['target']['path']=['missing']
    with rejects('path mismatch'):d.compare(left,bad)
    item=sample(0)
    item['items'][0]['initial_value']='<script>alert(1)</script> & "test"'
    changes=d.compare(left,item)
    example=dict(version='296',revision='baseline')
    report=render(dict(before=example,after=example,changes=changes,summary=d.summarize(changes)))
    assert '<script' not in report and '&lt;script&gt;' in report and '&amp;' in report and '&quot;' in report
    assert 'default-src' in report
    print('PASS: ID churn, reorder, typed change, reversed edges, properties, duplicates, escaping')


async def broken_pages():
    async def call(tool,**kwargs):
        if tool=='demo_status':return {'revision':'head'}
        return dict(schema_version=1,current='head',comparison_id='token',before={'revision':'baseline'},
                    after={'revision':'head'},summary=d.summarize([{'section':'items','kind':'group','action':'added'}]),
                    total=1,offset=0,next_offset=None,results=[{}])
    try:await collect(call)
    except RuntimeError as exc:assert 'Content verification' in str(exc)
    else:raise AssertionError('Corrupt comparison was accepted')
    print('PASS: inconsistent page content rejected')


def corruption():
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
                (stage/'Examples'/'Examples.fdb').write_bytes(b'next')
                new=s.publish(stage,base,'apply')
            extra='f'*32
            assert extra!=stage.name
            shutil.copytree(stage,lab/'jobs'/extra)
            (lab/'jobs'/extra/'revision.json').write_text(json.dumps(dict(new,revision=extra)))
            with rejects('committed demo history'):s.snapshots([extra])
            with rejects('committed demo history'):s.snapshots(['../lab'])
            assert s.snapshots(['baseline'])[0]==stage.name
            (folder/'Examples.fdb').write_bytes(b'altered')
            with rejects('integrity'):s.snapshots(['baseline'])
            (folder/'Examples.fdb').write_bytes(b'synthetic')
            record=stage/'revision.json'
            def edit(**kwargs):record.write_text(json.dumps(dict(new,**kwargs)),encoding='utf8')
            edit(parent_sha256='0'*64)
            with rejects('parent integrity'):s.snapshots(['baseline'])
            edit(parent=stage.name)
            with rejects('Cyclic'):s.snapshots(['baseline'])
            edit(parent_sha256=None)
            with rejects('Malformed'):s.snapshots(['baseline'])
            assert s.pointer()==stage.name
    print('PASS: orphan revision, traversal, snapshot tampering, inconsistent chain and cyclic metadata')


if __name__=='__main__':
    compare()
    asyncio.run(broken_pages())
    corruption()
    print('PASS')
