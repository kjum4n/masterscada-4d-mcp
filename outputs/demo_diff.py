"""Canonical comparison of the offline Examples inventory.

IDs are local to one save. Identity is the exact (kind, path) or a directed
pair of semantic endpoints including their properties. Retargeting therefore
produces a removal and an addition, never a guessed rename.
"""
from collections import Counter
from hashlib import sha256
import json
from mcp.server.mcpserver.exceptions import ToolError

TECHNICAL={'id','parent_id','definition_id','template_id','data_type_id'}
ACTIONS=('added','removed','modified')
SECTIONS=('items','connections')


def fingerprint(value):
    payload=json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False)
    return sha256(payload.encode('utf8')).hexdigest()


def canonical(data):
    out={section:{} for section in SECTIONS}
    items={}
    for item in data['items']:
        key=(item['kind'],tuple(item['path']))
        if key in out['items'] or item['id'] in items:
            raise ToolError('Ambiguous item identity in inventory')
        items[item['id']]=key
        out['items'][key]={k:v for k,v in item.items() if k not in TECHNICAL}

    def endpoint(pin):
        if pin['id'] not in items:
            raise ToolError('Unresolved connection endpoint')
        kind,path=items[pin['id']]
        if tuple(pin['path'])!=path:
            raise ToolError('Connection endpoint path mismatch')
        return dict(kind=kind,path=list(path),property=pin.get('property'))

    def key_of(endpoint):
        return endpoint['kind'],tuple(endpoint['path']),endpoint['property'] or ''

    for edge in data['connections']:
        source=endpoint(edge['source'])
        target=endpoint(edge['target'])
        key=(edge['kind'],key_of(source),key_of(target))
        if key in out['connections']:
            raise ToolError('Duplicate logical connection in inventory')
        out['connections'][key]=dict(kind=edge['kind'],source=source,target=target)
    return out


def compare(before,after):
    left,right=canonical(before),canonical(after)
    changes=[]
    for section in SECTIONS:
        a,b=left[section],right[section]
        for key in sorted(a.keys()|b.keys()):
            old,new=a.get(key),b.get(key)
            if old==new:continue
            action='added' if old is None else 'removed' if new is None else 'modified'
            row=dict(section=section,action=action,kind=key[0],before=old,after=new)
            if action=='modified':
                row['fields']=sorted(k for k in old.keys()|new.keys()
                                     if k not in old or k not in new or old[k]!=new[k])
            changes.append(row)
    return changes


def summarize(changes):
    counts={}
    for section in SECTIONS:
        counter=Counter(r['action'] for r in changes if r['section']==section)
        counts[section]={action:counter[action] for action in ACTIONS}
    return dict(total=len(changes),counts=counts,
                by_kind=dict(sorted(Counter(r['kind'] for r in changes).items())),
                content_id=fingerprint(changes))


def select(changes,section,action,prefix):
    if len(prefix)>36 or any(not s or len(s)>256 for s in prefix):
        raise ToolError('Invalid prefix')
    prefix=[s.casefold() for s in prefix]
    for row in changes:
        if section!='all' and row['section']!=section:continue
        if action!='all' and row['action']!=action:continue
        item=row['after'] or row['before']
        if prefix:
            paths=([item['path']] if row['section']=='items' else
                   [item['source']['path'],item['target']['path']])
            if not any([s.casefold() for s in p[:len(prefix)]]==prefix for p in paths):continue
        yield row

