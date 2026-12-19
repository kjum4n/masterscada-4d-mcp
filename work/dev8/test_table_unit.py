from pathlib import Path
from unittest.mock import patch
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import runtime_online as a
from pydantic import ValidationError
def row(t,x,q='good'):return dict(source_ms=t,value=x,quality=q,quality_code=0 if q=='good' else 1)
pens=[a.TablePen(tag='A',mode='line'),a.TablePen(tag='B',mode='step')]
data=dict(A=[row(1,0),row(11,10)],B=[row(6,False),row(11,True)])
r=a.table_rows(pens,data,1,16,0,10)
assert [x['time_ms'] for x in r]==[1,6,11]
assert r[1]['cells']['A']==dict(origin='line',value=5,estimated=True,anchor_ms=[1,11])
assert not r[1]['cells']['B']['value'] and r[1]['cells']['B']['usable']
assert r[0]['cells']['B']['origin']=='missing'
s=a.table_rows(pens,data,1,16,3,10)
assert len(s)==6 and s[2]['cells']['B']==dict(origin='step',value=False,anchor_ms=[6],estimated=True)
assert s[-1]['cells']['A']['origin']=='missing' and s[-1]['cells']['B']['value'] is True
def cell(points,mode='line',gap=20,t=6):return a.table_cells(points,[t],mode,gap)[0]
assert cell(data['A'],'exact')['origin']=='missing'
assert cell(data['A'],'line',9)['origin']=='gap'
assert cell(data['A'],'step',4)['origin']=='gap'
assert cell(data['A'],'step',5)['value']==0
assert cell([row(1,1),row(1,3),row(11,1)])['origin']=='duplicate_anchor'
assert cell([row(6,1),row(6,2)])['origin']=='duplicate'
for bad in [row(6,None),row(6,2,'unknown'),row(6,2,'nonzero')]:
    assert not cell([bad])['usable']
    assert cell([bad,row(8,3)],t=7)['origin']=='invalid_anchor'
    assert cell([bad],mode='step',t=7)['origin']=='invalid_anchor'
try:a.TablePen(tag='A',mode='spline')
except ValidationError:pass
else:raise AssertionError('invalid mode')
p=dict(tags={'A':[1,'REAL'],'B':[2,'BOOL']})
a._windows.clear()
def fetch(*_):return dict(connection='connected',session='test',samples=r)
def page(pens,step=0,cursor=None):return a.trend_table(pens,10,step,10,2,cursor)
with patch.object(a,'profile',return_value=p),patch.object(a,'observe',side_effect=fetch) as obs,patch.object(a,'state',return_value='test') as state:
    first=page(pens)
    token=first['next_cursor']
    assert 'session' not in first and first['rows']==r[:2] and token
    for bad in [lambda:page(pens,1),lambda:page(pens*2),lambda:page([]),lambda:page([a.TablePen(tag='B',mode='line')]),
                lambda:page(pens[::-1],cursor=token),lambda:a.history_page('A',cursor=token)]:
        try:bad()
        except a.ToolError:pass
        else:raise AssertionError('invalid page')
    last=page(pens,cursor=token)
    assert last['rows']==r[2:] and last['offset']==2 and not last['next_cursor'] and obs.call_count==1
    first=page(pens)
    state.return_value='new'
    assert page(pens,cursor=first['next_cursor'])==dict(connection='runtime_restarted')
import io,csv
tags=['A','B']
data['A'][1]['value']=11.5
grid=a.table_rows(pens,data,1,11,0,10)
for localized in [False,True]:
    combined=a.table_csv(tags,grid[:2],True,localized)+a.table_csv(tags,grid[2:],False,localized)
    parsed=list(csv.DictReader(io.StringIO(combined),delimiter=';' if localized else ','))
    assert len(parsed)==3 and parsed[0]['B.value']=='' and parsed[1]['B.value']=='0'
    assert parsed[1]['A.value']==('5,75' if localized else '5.75')
    assert parsed[1]['A.anchor_after_ms']=='11' and parsed[1]['A.quality']==''
    assert parsed[2]['A.quality_code']=='0' and parsed[2]['A.usable']=='1'
    assert parsed[2]['B.value']=='1'
try:a.table_csv(['=A'],[],True,False)
except a.Fault:pass
else:raise AssertionError('bad header')
print('PASS inline CSV, single header, localized decimals, anchor times, missing cells and BOOL values')
print('PASS trend table union, grid, interpolation, quality, gap limits, single snapshot, cursor binding and restart')
