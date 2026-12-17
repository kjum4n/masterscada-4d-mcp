"""Read via MCP only, then write CSV and JSON locally into a new export folder."""
import asyncio,csv,json,tempfile,os
from uuid import uuid4
from client import connect,here


import argparse,re,sys
from collections import Counter


def require(ok,message):
    if not ok:raise RuntimeError(message)


def valid_id(value):
    return isinstance(value,str) and re.fullmatch(r'baseline|[a-f0-9]{32}',value)


async def select(call,revision,expected_revision):
    options={}
    if revision is not None:options['revision']=revision
    if expected_revision is not None:options['expected_revision']=expected_revision
    overview=await call('demo_overview',**options)
    rev=overview['revision']
    current=overview['current'] if revision is not None else rev
    require(valid_id(rev) and valid_id(current) and overview['project']=='demo'
            and re.fullmatch('[0-9a-f]{64}',overview['sha256']) and isinstance(overview['version'],str)
            and (revision is None or rev==revision) and (expected_revision is None or current==expected_revision),
            'Unexpected snapshot')
    return overview,dict(options,expected_revision=current)


def verify_header(overview,response):
    fields=('project','revision','sha256','version','current')
    require(all(response.get(k)==overview.get(k) for k in fields),'Inconsistent snapshot')


async def pages(call,tool,overview,options,limit,total=None):
    require(type(limit) is int and 1<=limit<=100,'Invalid page size')
    records=[]
    while True:
        start=len(records)
        page=await call(tool,**options,offset=start,limit=limit)
        verify_header(overview,page)
        if tool=='demo_export':
            require(page['section']==options['section'] and page['schema_version']==1,'Unexpected export schema')
        if total is None:total=page['total']
        require(type(total) is int and total>=0 and total==page['total'] and page['offset']==start,
                'Invalid page range')
        end=min(start+limit,total)
        rows=page['results']
        require(isinstance(rows,list) and len(rows)==end-start and
                page['next_offset']==(end if end<total else None),'Incomplete or overlapping pages')
        records.extend(rows)
        if end==total:return records


def validate(data):
    summary=data['overview']
    require(valid_id(summary['revision']),'Invalid snapshot ID')
    items=data['items']
    edges=data['connections']
    by_id={r['id']:r for r in items}
    require(len(by_id)==len(items)==summary['total_items'] and all(type(k) is int for k in by_id)
            and len(edges)==summary['total_connections'],'Duplicate ID or incomplete export')
    require(dict(Counter(r['kind'] for r in items))==summary['counts']
            and dict(Counter(r['kind'] for r in edges))==summary['links'],'Unexpected inventory counts')
    seen=set()
    for e in edges:
        a,b=e['source'],e['target']
        key=('read_value',a['id'],b['id']) if e['kind']=='read_value' else ('link',e['id'])
        require(key not in seen and (e['id'] is None if e['kind']=='read_value' else type(e['id']) is int),
                'Invalid or repeated connection')
        seen.add(key)
        for endpoint in (a,b):
            i=endpoint['id']
            require(type(i) is int and i in by_id and endpoint['path']==by_id[i]['path'],'Unexpected endpoint')


async def collect(call,limit=50,revision=None,expected_revision=None):
    summary,options=await select(call,revision,expected_revision)
    data=dict(schema_version=1,overview=summary)
    for section in ('items','connections'):
        data[section]=await pages(call,'demo_export',summary,dict(options,section=section),limit,
                                  summary['total_'+section])
    validate(data)
    return data


def cell(value):
    if isinstance(value,list):value=' / '.join(value)
    if isinstance(value,str) and value.lstrip().startswith(('=','+','-','@')):
        return "'"+value
    return value


def flatten(item):
    row={}
    for k,v in item.items():
        if isinstance(v,dict):
            row.update({k+'_'+name:field for name,field in v.items()})
        else:row[k]=v
    return row


def save(data,root):
    validate(data)
    root.mkdir(exist_ok=True)
    if root.resolve()!=root:raise RuntimeError('Unexpected export path')
    final=root/(data['overview']['revision']+'-'+uuid4().hex[:10])
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        from pathlib import Path
        folder=Path(tmp)
        (folder/'inventory.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
        for section in ('items','connections'):
            rows=[flatten(r) for r in data[section]]
            keys=list(dict.fromkeys(k for r in rows for k in r)) or ['id','kind']
            with (folder/(section+'.csv')).open('x',encoding='utf-8-sig',newline='') as f:
                writer=csv.DictWriter(f,fieldnames=keys,delimiter=';')
                writer.writeheader()
                writer.writerows({k:cell(v) for k,v in row.items()} for row in rows)
        os.rename(folder,final)
    return final


async def main():
    parser=argparse.ArgumentParser(description='Выгрузка снимка Examples в новую папку exports')
    parser.add_argument('--revision',help='Сохранённая ревизия или baseline')
    parser.add_argument('--expected-revision',help='Ожидаемая текущая ревизия')
    args=parser.parse_args()
    async with connect() as (_,call):
        data=await collect(call,revision=args.revision,expected_revision=args.expected_revision)
    print(save(data,here/'exports'))


if __name__=='__main__':
    try:asyncio.run(main())
    except Exception as exc:
        while isinstance(exc,BaseExceptionGroup):exc=exc.exceptions[0]
        print('Экспорт не выполнен.',str(exc)[:250],file=sys.stderr)
        sys.exit(3)
