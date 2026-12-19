from pathlib import Path
from unittest.mock import patch
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import runtime_online as a
def point(ms,v=1,q='good'):return dict(source_ms=ms,value=v,quality=q)
def col(tag,mode='exact',primary=True):return a.ChangeColumn(tag=tag,mode=mode,primary=primary)
columns=[col('A'),col('B',primary=False),col('C','last',False)]
def run(secondary,past):
    series={'A':[point(100,False),point(111,True),point(141,False)],'B':secondary,'C':past}
    return [r['cells'] for r in a.change_rows(columns,series,10,20)]
r=run([point(110,0),point(131,1)],[point(80,0),point(112,7)])
assert r[0]['B']['value']==0 and r[0]['B']['offset_ms']==10
assert r[1]['B']['origin']=='missing' and r[2]['B']['offset_ms']==-10
assert r[0]['C']['origin']=='held' and r[0]['C']['value']==0
assert r[1]['C']['origin']=='expired' and r[1]['C']['source_ms']==80
r=run([point(99),point(100),point(122)],[point(100),point(110,None),point(121,2,'unknown')])
assert r[0]['B']['origin']=='ambiguous' and r[0]['C']['origin']=='exact'
assert r[1]['C']['origin']==r[2]['C']['origin']=='invalid'
expired=run([],[point(120,2,'unknown')])[2]['C']
assert expired['origin']=='expired' and expired['source_quality']=='unknown'
assert run([],[point(100),point(100)])[0]['C']['origin']=='ambiguous'
assert run([],[point(101)])[0]['C']['origin']=='missing'
s=dict(A=[point(100),point(110),point(120)],B=[point(110),point(500)])
r=a.change_rows([col('A'),col('B')],s,10,10)
assert [x['time_ms'] for x in r]==[100,120,500]
assert r[0]['cells']['A']['origin']=='ambiguous' and r[1]['cells']['B']['origin']=='missing'
assert not a.change_rows([col('A'),col('B',primary=False)],dict(A=[],B=[point(100)]),0,1)
with patch.object(a,'profile',return_value=dict(tags={'A':[1,'BOOL']})),patch.object(a,'observe',side_effect=AssertionError):
    for cols,db in [([col('A',primary=False)],1),([col('A'),col('A')],1),([col('B')],1),([col('A')],1001)]:
        try:a.change_preview(cols,1,db,100,1,None)
        except a.ToolError:pass
        else:raise AssertionError('invalid change request')
print('PASS primary selection, bounded hold, no future values, closed deadband, no chaining, ambiguity and single use')
