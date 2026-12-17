"""Synthetic page and CSV fault injection. No SCADA files or server required."""
import asyncio,csv,tempfile,json
from pathlib import Path
from copy import deepcopy
from export_demo import collect,save,cell
from find_demo import arguments,search


async def main():
    head='a'*32
    rev='b'*32
    meta=dict(current=head,revision=rev,project='demo',version='299',sha256='d'*64)
    items=[dict(id=i,kind='parameter',name=name,path=['Датчик',name]) for i,name in enumerate((' =123','-1','+7','@cmd'))]
    def end(i):return dict(id=i,path=items[i]['path'])
    edges=[dict(id=None,kind='read_value',source=end(0),target=end(i)) for i in range(1,4)]
    summary=dict(meta,total_items=4,total_connections=3,counts={'parameter':4},links={'read_value':3})
    async def run(change=None,find=False):
        async def call(name,**k):
            assert k['revision']==rev and k['expected_revision']==head
            if name=='demo_overview':return deepcopy(summary)
            section=k.get('section','items')
            data=items if section=='items' else edges
            start=k['offset']
            stop=start+k['limit']
            page=deepcopy(dict(meta,offset=start,total=len(data),section=section,schema_version=1,
                               next_offset=stop if stop<len(data) else None,results=data[start:stop]))
            if change:change(page)
            return page
        if find:return await search(call,arguments(['--expected-revision',head,'--revision',rev]))
        return await collect(call,2,rev,head)
    result=await run()
    assert result['items']==items and result['connections']==edges
    for k,value in dict(revision=head,current=rev,project='x',version='300',sha256='f'*64,section='mixed',schema_version=2,
                        offset=1,next_offset=4,results=[],total=3).items():
        try:await run(lambda p:p.update({k:value}) if p['offset']==2 and p['section']=='items' else None)
        except RuntimeError:pass
        else:raise AssertionError(k)
    for part,change in [('items',lambda row:row.update(id=0)),
                        ('connections',lambda row:row.update(target=end(1))),
                        ('connections',lambda row:row['target'].update(path=['Подмена'])),
                        ('connections',lambda row:row['source'].update(id=9999)),
                        ('items',lambda row:row.update(kind='screen'))]:
        try:await run(lambda p:change(p['results'][0]) if p['offset']==2 and p['section']==part else None)
        except RuntimeError:pass
        else:raise AssertionError(part)
    for k in ('sha256','current','revision'):
        try:await run(lambda p:p.update({k:'wrong'}),find=True)
        except RuntimeError:pass
        else:raise AssertionError(k)
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp).resolve()/'exports'
        first=save(result,root)
        second=save(result,root)
        assert first!=second and len(list(root.iterdir()))==2
        assert json.loads((first/'inventory.json').read_bytes())==result
        with (second/'items.csv').open(encoding='utf-8-sig',newline='') as f:
            assert [r['name'] for r in csv.DictReader(f,delimiter=';')]==["'"+i['name'] for i in items]
        bad=deepcopy(result)
        bad['overview']['revision']='../escape'
        try:save(bad,root)
        except RuntimeError:pass
        else:raise AssertionError('unsafe filename')
        assert len(list(root.iterdir()))==2 and len(list(root.parent.iterdir()))==1
    assert cell(-1)==-1 and cell(['=123','text'])=="'=123 / text"
    print('PASS snapshot, head, SHA, page, counts, item and endpoint consistency, new folders, safe CSV and exact JSON')


if __name__=='__main__':asyncio.run(main())
