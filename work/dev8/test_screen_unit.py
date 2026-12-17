"""Small synthetic cases. Do not open a database or start a server."""
import asyncio,tempfile
from pathlib import Path
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch
from screen_demo import render,save,collect
import xml.etree.ElementTree as ET


def parse_report(content):
    doc=ET.fromstring(content)
    ids=[item.attrib['id'] for item in doc.iter() if 'id' in item.attrib]
    assert len(set(ids))==len(ids)
    for item in doc.iter():
        tag=item.tag.split('}')[-1]
        assert tag not in ('script','img','iframe','object','embed','form','input','button','image','use','link','base')
        for k,v in item.attrib.items():
            assert not k.startswith('on') and k not in ('src','srcset','style')
            if k=='href':assert v.startswith('#') and v[1:] in ids
    assert "default-src 'none'" in content and 'url(' not in content.lower()
    return doc


def reject(fn):
    try:fn()
    except ValueError:return
    raise AssertionError('Expected rejection')


def test():
    injected='"><script>bad()</script><a href="file:///no"/> & текст'
    screen=dict(kind='screen',id=1,path=['Окно',injected],startup=False,width=400,height=150,background='#FF112233')
    element=dict(kind='element',id=2,name=injected,parent_id=1,template='Текст',text=injected,
                 x=23,y=34,width=300,height=60,z=2,fill='#00223344',color='#104050',font_size=13)
    row=dict(element=element,number=1,commands=[],bindings=[])
    summary=dict(elements=1,connected=0,bindings=0,commands=0)
    meta=dict(revision='baseline',sha256='a'*64,version='222')
    data=dict(windows=[dict(screen=screen,rows=[row],summary=summary)],overview=meta)
    def verify():return render(data)
    content=verify()
    doc=parse_report(content)
    assert injected not in content and '&lt;script&gt;' in content
    assert doc.find('.//{*}svg/{*}a/{*}text').text==injected
    assert 'fill="#223344" fill-opacity="0.000"' in content
    for target,key,value in [(screen,'width',float('nan')),(element,'x',True),(element,'color','url(#external)'),
                             (element,'fill','#111111" onclick="x'),(element,'y',float('inf')),
                             (element,'width',-1),(element,'height',0),(element,'id',-3),(element,'id','x'),
                             (row,'number',False),(element,'font_size',-3),(screen,'id',0),
                             (meta,'revision','../x'),(meta,'sha256','1'*63),(element,'name','\0')]:
        old=target[key]
        target[key]=value
        reject(verify)
        target[key]=old
    element['x']=-1
    assert 'Выход за границы' in verify()
    element['x']=23
    data['windows'].append(deepcopy(data['windows'][0]))
    reject(verify)
    data['windows'].pop()
    with tempfile.TemporaryDirectory() as folder,patch('screen_demo.uuid4',return_value=SimpleNamespace(hex='1'*32)):
        root=Path(folder).resolve()
        file=save(data,root)
        reject(lambda:save(data,root))
        assert file.read_text(encoding='utf8')==content and len(list(root.iterdir()))==1
    data['windows'].clear()
    reject(verify)
    print('PASS: escaped markup, local fragments, colors, dimensions, duplicates, out-of-bounds flag, no overwrite')


async def test_pages():
    meta=dict(current='baseline',revision='baseline',sha256='a'*64,version='0',project='demo',
              section='overview',total_items=2,counts={},links={})
    page=dict(meta,section='items',total=2,offset=0,next_offset=1,results=[dict(kind='object')])
    async def call(tool,**args):
        if tool=='demo_status':return dict(revision=meta['revision'],sha256=meta['sha256'])
        if args['section']=='overview':return meta
        if args['offset']==0:return page
        return dict(page,offset=1,next_offset=None,**corrupt)
    for corrupt in [dict(total=1),dict(sha256='b'*64),dict(current='stale'),dict(results=[]),dict(section='connections')]:
        try:await collect(call,limit=1)
        except ValueError:continue
        raise AssertionError('Accepted inconsistent data')
    print('PASS: truncated or inconsistent pages rejected')


if __name__=='__main__':
    test()
    asyncio.run(test_pages())
