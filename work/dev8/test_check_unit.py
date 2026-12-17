"""Small, independent in-memory model, with known layout defects and duplicate endpoints."""
from pathlib import Path
import sys,copy,asyncio,tempfile
from unittest.mock import patch
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from outputs import demo_graph as graph,demo_check as dc
from test_store import rejects
from check_screen import collect,save,render


def fixture():
    meta=dict(screen=['A','Окно'],instances=[dict(path=['A','P'],template='Насос')],elements=2,bindings=1,commands=1)
    steps=[dict(op='screen',width=180,height=100,background='#ffffff',elements=[
        dict(name='Лампа',kind='Овал',x=8,y=9,width=28,height=28,fill='#33aa99'),
        dict(name='Старт',kind='Кнопка',x=10,y=50,width=110,height=34,fill='#233742',
             color='#ffffff',text='Пуск',font_size=15)]),
        dict(op='bind',bindings=[dict(element='Лампа',source=['A','P','Работа'],property='visible')]),
        dict(op='commands',commands=[dict(element='Старт',target=['A','P','Пуск'])]),dict(op='startup')]
    items={}
    def node(i,kind,name,parent,**fields):
        path=(items[parent]['path'] if parent else [])+[name]
        items[i]=dict(id=i,name=name,kind=kind,path=path,parent_id=parent,**fields)
    node(1,'object','A',None)
    node(2,'instance','P',1,template='Насос')
    node(3,'parameter','Работа',2,data_type='BOOL')
    node(4,'parameter','Пуск',2,data_type='BOOL')
    node(5,'screen','Окно',1,width=180,height=100,background='#FFFFFFFF',startup=True)
    node(6,'element','Лампа',5,template='Овал',x=8,y=9,z=1,width=28,height=28,fill='#FF33AA99')
    node(7,'element','Старт',5,template='Кнопка',x=10,y=50,z=2,width=110,height=34,fill='#FF233742',
         color='#ffffffff',text='Пуск',font_size=15)
    node(8,'screen','Другое',1,startup=False)
    node(9,'element','Старт',8,template='Кнопка с фиксацией')
    def ref(i,**kw):return dict(id=i,path=items[i]['path'],**kw)
    edges=[dict(id=21,kind='binding',source=ref(3),target=ref(6,pin_id=11,property='Designer.Layer.IsVisible')),
           dict(id=22,kind='command',source=ref(7,pin_id=12,property='Designer.Layout.IsChecked'),target=ref(4)),
           dict(id=23,kind='command',source=ref(9,pin_id=13,property='Designer.Layout.IsChecked'),target=ref(4))]
    return meta,steps,items,edges


def test():
    spec,steps,items,edges=fixture()
    def scan():
        g=graph.Graph(dict(items=list(items.values()),connections=edges))
        return dc.check(g,spec,steps)
    def issues():
        summary,rows=scan()
        bad=[r for r in rows if r['status']!='match']
        assert summary['differences']==len(bad)
        return bad
    assert not issues() and scan()[0]['checked']==6
    for i,key,value,field in [(2,'template','Труба','template'),(3,'data_type','REAL','data_type'),
        (4,'parent_id',1,'owner'),(5,'startup',False,'startup'),(8,'startup',True,'startup_count'),
        (6,'x',9,'x'),(6,'z',3,'z'),(7,'text','Стоп','text'),(7,'font_size',16,'font_size'),
        (5,'background','#7fffffff','background'),(7,'fill','#FF000000','fill'),(7,'height',True,'height')]:
        old=items[i][key];items[i][key]=value
        diff=issues()
        assert len(diff)==1 and diff[0]['status']=='different' and field in diff[0]['fields'],diff
        items[i][key]=old
    items[7]['template']='Кнопка с фиксацией'
    assert [r['fields'] for r in issues()]==[['template'],['button_action']]
    items[7]['template']='Кнопка'
    print('PASS: ARGB, geometry, Z, captions, button type, data type, ownership and startup')
    edges[0]['target']['property']='Designer.Font.Text'
    assert issues()[0]['fields']==['property']
    edges[0]['target']['property']='Designer.Layer.IsVisible'
    edges[0]['target']['pin_id']=None
    assert issues()[0]['fields']==['pin']
    edges[0]['target']['pin_id']=11
    edges.append(dict(edges[0],id=35))
    assert issues()[0]['status']=='ambiguous' and issues()[0]['actual']['count']==2
    edges.pop()
    items[20]=dict(items[4],id=20)
    assert issues()[0]['fields']==['parameter_count']
    del items[20]
    items[20]=dict(items[6],id=20)
    assert issues()[0]['status']=='ambiguous'
    del items[20]
    items[20]=dict(items[5],id=20,startup=False)
    assert issues()[0]['status']=='ambiguous'
    del items[20]
    swapped=edges[0]
    swapped['source'],swapped['target']=swapped['target'],swapped['source']
    with rejects('endpoint types'):scan()
    swapped['kind']='command'
    assert sorted(r['status'] for r in issues())==['missing','unexpected']
    edges.pop(0)
    assert issues()[0]['status']=='missing'
    print('PASS: wrong pins, direction, missing connections, duplicate screens, elements and tags')
    items[99]=dict(items[6],id=99,name='<b>',path=['A','Окно','<b>'])
    items[7]['text']='<script>alert(1)</script>'
    summary,rows=scan()
    report=dict(summary=summary,results=rows,screen=spec['screen'],scenario='station',scenario_sha256='a'*64)
    data=dict(version=1,revision='baseline',sha256='a'*64,checked=summary['checked'],differences=summary['differences'],reports=[report])
    html=render(data)
    assert '<script>' not in html and '&lt;script&gt;' in html and '&lt;b&gt;' in html
    assert 'Лишнее' in html and 'Отсутствует' in html and 'Расхождение' in html
    with tempfile.TemporaryDirectory() as folder,patch('check_screen.uuid4',return_value=SimpleNamespace(hex='a'*32)):
        root=Path(folder).resolve()
        dest=save(data,root)
        try:save(data,root)
        except FileExistsError:pass
        else:raise AssertionError('Overwrote export')
        assert (dest/'check.html').read_text(encoding='utf8')==html
    print('PASS: escaped mismatches and no overwrite')


async def stale():
    page=dict(project='demo',current='baseline',revision='baseline',sha256='a'*64,schema_version=1,
              scenario='station',include_matches=True,section='all',total=2,summary=dict(checked=2),
              report_id='1',results=[dict(section='elements',path=['a'])],offset=0,next_offset=1)
    async def fake(tool,**args):
        if tool=='demo_status':return dict(revision='baseline',sha256='a'*64)
        if not args['offset']:return page
        assert args['report_id']=='1'
        return dict(page,offset=1,next_offset=None,**corrupt)
    for corrupt in (dict(report_id='2'),dict(current='stale'),dict(results=[]),dict(sha256='x'),{}):
        try:await collect(fake,'station',limit=1)
        except ValueError:continue
        raise AssertionError('Inconsistent or duplicate pages accepted')
    print('PASS: stale, truncated and repeated pages rejected')


if __name__=='__main__':
    test()
    asyncio.run(stale())
