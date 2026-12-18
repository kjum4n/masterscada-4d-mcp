"""Derive a project enumeration, never rewrite labels used by existing bindings."""
import re
if __package__:from . import logic_model as m
else:import logic_model as m
n=m.n
check=n.check

def prepare(rows,source,name,labels,update_existing=False):
    item=next((e for e in rows if e['id']==source),None)
    if update_existing:
        check(item and name==item['name'] and labels!=[v['name'] for v in item['values']],'expected existing enum name and changed labels')
        for i,v in enumerate(item['values']):
            if i<len(labels) and labels[i]!=v['name']:
                check(all(w['name'].casefold()!=labels[i].casefold() for w in item['values']),'choose a fresh label')
    else:
        check(item and re.fullmatch(m.st.ID,name) and name.upper() not in m.st.WORDS and
              not any(name.casefold()==e['name'].casefold() for e in rows),'unknown enum or reserved/duplicate name')
    values=item['values']
    check(1<=len(labels)==len(values)<=128 and len(set(v.casefold() for v in labels))==len(labels) and
          all(re.fullmatch(r'[A-Za-zА-Яа-яЁё0-9][A-Za-zА-Яа-яЁё0-9_ -]{0,62}',v) and v==v.strip() for v in labels),
          'provide unique plain labels, one per source value')
    codes=[v['code'] for v in values]
    check(all(re.fullmatch(r'-?\d{1,10}',v or '') for v in codes) and len({int(v) for v in codes})==len(values),'ambiguous codes')
    return [dict(name=a,code=b) for a,b in zip(labels,codes)]

def derive(revision,source,name,labels,plan=None,update_existing=False):
    with n.store.editor_lock():
        h=n.head()
        check(h['revision']==revision,'stale revision')
        with n.scratch(n.directory(revision),h['files']) as job:
            def invoke(**kw):
                return n.store.invoke(job,'native',dict(job=job,logic=dict(units=[],**kw)))
            before=invoke()
            expected=prepare(before['enums'],source,name,labels,update_existing)
            previous=next(e for e in before['enums'] if e['id']==source)
            args=dict(source=source,name=name,labels=labels,update_existing=update_existing)
            digest=m.st.digest([n.store.VERSION,revision,h['files'],before,args])
            if plan is None:return dict(saved=False,plan_id=digest,revision=revision,source=source,name=name,values=expected,previous=previous,update_existing=update_existing)
            check(plan==digest,'plan mismatch')
            k=invoke(enumeration=args)['id']
            after=invoke()
            new=[e for e in after['enums'] if e['id']==k]
            if update_existing:
                check(k==source,'enum ID changed')
                for row,label in zip(previous['values'],labels):row['name']=label
            else:
                after['enums']=[e for e in after['enums'] if e['id']!=k]
            check(before==after and len(new)==1 and new[0]['name']==name and
                  [dict(name=v['name'],code=v['code']) for v in new[0]['values']]==expected,'enum readback mismatch')
            n.publish(job,h['rows'],revision)
            return dict(saved=True,parent=revision,revision=job,plan_id=digest,reopened=True,**{("updated" if update_existing else "created"):new[0]})
