from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import native_design as d
from pydantic import ValidationError
keys=['LoLo','Lo','Hi','HiHi']
base=dict(id=1,editable=True,kind='MasterSCADA.Scale.AI',minimum=0,maximum=100,
          values=dict(zip(keys,[1,10,90,99])),enabled=dict.fromkeys(keys,True),
          priorities=dict.fromkeys(keys,500),messages=dict.fromkeys(keys,'Before'))
before={}
after={}
for k,v in zip(keys,[2,11,88,98]):
    before.update({k:base['values'][k],k+'Text':'Before',k+'Priority':500})
    after.update({k:v,k+'Text':'Стенд '+k,k+'Priority':600})
edit=d.ScaleEdit(id=1,expected=before,values=after)
rows,changes,jobs=d.scale_prediction([base],[edit])
assert len(changes)==12 and set(jobs[0])=={'id','values','messages','priorities'}
assert rows[0]['messages']['HiHi']=='Стенд HiHi' and base['messages']['HiHi']=='Before'
entry=d.journal_entry(dict(parent=None,revision='a'*32,design_summary=d.summarize(changes)))
assert entry['changes']==12 and 'Стенд' not in str(entry) and 'Before' not in str(entry)
assert not d.scale_prediction(rows,[d.ScaleEdit(id=1,expected=after,values=after)])[1]
msg=d.ScaleEdit(id=1,expected={'HiText':'Before'},values={'HiText':'New'})
assert d.scale_prediction([base],[msg])[2]==[dict(id=1,messages={'Hi':'New'})]
for field,original,proposal in (
    [('HiText','Before',v) for v in ('',' ','<tag>','{x}','@r','=r','\n','A\tB','x'*181,'x\\y',5)]+
    [('LoPriority',500,v) for v in ('500',True,2.1,0,1001,-1)]+
    [('Hi',90,'91'),('LoPriority',501,600),('LoText','Outdated','OK'),('UseHi',True,False)]):
    try:d.scale_prediction([base],[d.ScaleEdit(id=1,expected={field:original},values={field:proposal})])
    except (d.p.ToolError,ValidationError):pass
    else:raise AssertionError(field)
try:d.scale_prediction([base,dict(base,id=2,editable=False)],[msg,msg.model_copy(update=dict(id=2))])
except d.p.ToolError:pass
else:raise AssertionError('partial batch')
assert base['messages']['Hi']=='Before'
print('PASS 12 scale fields, text only, stale guards, input validation, batch rejection and journal privacy')
