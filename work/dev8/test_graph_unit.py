"""Synthetic model tests for graph semantics, independent of the database."""
from pathlib import Path
import sys,copy
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from outputs import demo_graph as g
from test_store import rejects


def fixture():
    items={}
    def node(i,kind,parent,name,**attrs):
        path=(items[parent]['path'] if parent else [])+[name]
        items[i]=dict(id=i,kind=kind,parent_id=parent,path=path,name=name,**attrs)
    node(1,'object',None,'Стенд')
    node(2,'instance',1,'Насос',template='Насос')
    node(3,'group',2,'Сигналы')
    for i in range(4,11):
        node(i,'parameter',3,'Тег_'+str(i),data_type='BOOL')
    node(20,'screen',1,'Окно')
    node(21,'element',20,'Кнопка',template='Кнопка',text='Пуск')
    node(22,'element',20,'Надпись',template='Текст')
    node(23,'instance',2,'Другой узел')
    node(24,'parameter',23,'Вложенный',data_type='INT')
    def endpoint(i,k=None):
        return dict(id=i,path=items[i]['path'],**(dict(property=k,pin_id=100+i) if k else {}))
    def pair(i,j):
        return dict(id=None,kind='read_value',source=endpoint(i),target=endpoint(j))
    edges=[pair(4,5),pair(4,6),pair(5,7),pair(6,7),pair(8,9)]
    edges.append(dict(id=40,kind='binding',source=endpoint(7),target=endpoint(21,'Designer.Layer.IsVisible')))
    edges.append(dict(id=41,kind='command',source=endpoint(21,'Designer.Layout.IsChecked'),target=endpoint(8)))
    edges.append(dict(id=42,kind='binding',source=endpoint(9),target=endpoint(22,'Designer.Font.Text')))
    return dict(items=list(items.values()),connections=edges),pair


def test():
    data,pair=fixture()
    shadow=copy.deepcopy(data)
    graph=g.Graph(data)
    assert graph.resolve(None,['Стенд','Насос'],{'instance'})==2
    stats,order,hops=graph.trace(4,'both',8)
    assert order==[0,1,2,3,5] and stats['nodes']==5 and not stats['cycle_detected']
    assert hops[5]==[dict(direction='outgoing',depth=3,route_ids=[4,5,7,21])]
    assert 6 not in order, 'Visibility cannot issue a command'
    stats,order,hops=graph.trace(8,'both',8)
    assert order==[4,6,7] and hops[6][0]['route_ids']==[21,8]
    assert hops[7][0]['route_ids']==[8,9,22]
    assert graph.trace(10,'both',8)[0]['connections']==0
    assert graph.trace(21,'incoming',1)[0]['limited_directions']==['incoming']
    assert not graph.trace(21,'incoming',3)[0]['depth_limited']
    assert graph.trace(7,'incoming',2)[1]==[2,3,0,1]
    assert graph.trace(5,'both',8)[1]==[0,2,5], 'No sideways traversal at shared parameters'
    summary,ids,params=graph.equipment(2)
    assert len(ids)==8 and params==[10,4,5,6,7,8,9] and summary['without_recorded_connections']==1
    assert graph.parameter(7)['incoming']==2 and graph.parameter(7)['outgoing']==1
    assert graph.describe(6)['button_action']=='momentary'
    assert graph.equipment(23)[2]==[24] and graph.equipment(23)[1]==[]
    assert graph.trace(4,'outgoing',1)[0]['depth_limited']
    assert data==shadow
    print('PASS: fan-out, diamond, UI input/output isolation, ownership and depth')
    data['connections'].append(pair(7,4))
    graph=g.Graph(data)
    summary,order,hops=graph.trace(4,'both',32)
    assert summary['cycle_detected'] and len(order)==len(set(order))==6
    assert {h['direction'] for h in hops[8]}=={'incoming','outgoing'}
    assert not graph.trace(4,'outgoing',1)[0]['cycle_detected']
    assert not graph.trace(8,'both',32)[0]['cycle_detected']
    data['connections'].append(pair(10,10))
    assert g.Graph(data).trace(10,'both',32)[0]['cycle_detected']
    print('PASS: true cycle, self-link, disconnected cycle and bounded search')
    data,pair=fixture()
    data['items'].append(dict(data['items'][0],id=999,kind='parameter',path=data['items'][3]['path']))
    with rejects('Ambiguous path'):g.Graph(data).resolve(None,data['items'][3]['path'],{'parameter'})
    data['items'].pop()
    data['connections'][0]['target']['path']=['unknown']
    with rejects('Unresolved'):g.Graph(data)
    data,pair=fixture()
    data['connections'][0]['kind']='command'
    with rejects('Unexpected'):g.Graph(data)
    for invalid in ([],[''],['..'],['a/b'],['a\\b'],['a:b'],['a']*41):
        with rejects('exact item names'):g.selector(None,invalid)
    print('PASS: ambiguous paths, missing endpoints, wrong flow type and invalid paths')


if __name__=='__main__':test()
