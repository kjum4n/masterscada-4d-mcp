"""End-to-end stdio test on an independently generated two-item Binary model."""
import asyncio,tempfile,zipfile,msgpack
from client import connect,here
from smoke import READ,OTHER


async def main():
    fixtures=here/'fixtures'
    fixtures.mkdir(exist_ok=True)
    if fixtures.resolve()!=fixtures:raise RuntimeError('Expected local fixtures directory')
    with tempfile.NamedTemporaryFile(dir=here/'fixtures',suffix='.zip',delete=False) as f:
        from pathlib import Path
        demo=Path(f.name)
    try:
        def records(rows):
            return b''.join(msgpack.packb(v) for row in rows for v in row)
        with zipfile.ZipFile(demo,'w') as z:
            z.writestr('demo/info.xml','<PersistProjectInfo><ProjectName>Synthetic</ProjectName><StoreTypeName>Binary</StoreTypeName></PersistProjectInfo>')
            z.writestr('demo/demo_types.ms4proj',records([(1,0,'Object',0),(2,0,'Own',0),(3,0,'DisplayName',0)]))
            z.writestr('demo/demo_items.ms4proj',records([(1,1),(2,1)]))
            z.writestr('demo/demo_links.ms4proj',records([(1,2,2)]))
            z.writestr('demo/demo_props_str.ms4proj',records([(1,3,0,'Группа'),(2,3,0,'Насос')]))
        async with connect() as (session,call):
            tools=(await session.list_tools()).tools
            assert len(tools)==len(READ|OTHER)
            assert {t.name for t in tools}==READ|OTHER
            assert {t.name for t in tools if t.annotations and t.annotations.read_only_hint}==READ
            path=str(demo)
            info=await call('project_info',path=path)
            assert info['ProjectName']=='Synthetic' and info['items']==2
            assert (await call('find_objects',path=path,query='нАсОс',parent=1))['results'][0]['id']==2
            assert (await call('object_links',path=path,item_id=2))['results'][0]['neighbor']['DisplayName']=='Группа'
            await call('project_info',path=str(here/'outside.zip'),error='fixtures')
            print('PASS: stdio,',len(tools),'tools,',len(READ),'read-only, synthetic Binary metadata, search and links')
    finally:
        demo.unlink()


if __name__=='__main__':asyncio.run(main())
