import sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import matrix as m
import runtime_online as a
def column(op,**kw):return m.Measure(op=op,label='Amount',unit='unit',**kw)
def flow(method,per='hour',gap=2):return column('flow',method=method,per=per,max_gap_seconds=gap)
def pt(t,x,q='good'):return dict(source_ms=t,value=x,quality=q)
line=[pt(1000,0),pt(3000,7200),pt(5000,0)]
def trial(measure,rows=line):
    return m.live_channel('A','indexed',rows,measure,1000,5000,1000)
a1=trial(flow('linear'))
assert [x['value'] for x in a1['buckets']]==[.5,1.5,1.5,.5] and a1['total']['value']==4
assert [x['value'] for x in trial(flow('step'))['buckets']]==[0,0,2,2]
assert trial(flow('step','minute'))['total']['value']==240
assert trial(flow('linear','second'))['total']['value']==14400
assert trial(flow('linear',gap=1))['total']['value'] is None
assert trial(flow('linear'),[line[0],line[1],line[1],line[2]])['total']['coverage']==0
assert trial(flow('linear'),[line[0],pt(2000,1,'unknown'),line[1],line[2]])['total']['coverage']==.5
assert trial(column('sum'))['total']['value']==7200
assert trial(column('mean'))['total']['value']==3600
assert trial(column('counter'),[pt(1000,4),pt(1500,1)])['total']['value'] is None
assert trial(column('counter'),[pt(1000,4),pt(1500,4)])['total']['value']==0
rows=[dict(group='Set',name='A',channels=[a1]),dict(group='set',name='B',channels=[a1])]
summary=m.live_summary(rows,[flow('linear')])
assert len(summary['groups'])==1 and summary['overall']['values']==[8] and not summary['overall']['partial']
rows.append(dict(group='Other',name='A',channels=[trial(flow('step'),[])]))
summary=m.live_summary(rows,[flow('linear')])
assert len(summary['groups'])==2 and summary['overall']['values']==[None] and summary['overall']['partial']
p=dict(tags={'A':[1,'REAL'],'B':[2,'BOOL']})
def machine(t):return m.LiveEquipment(group='Line',name='Pump',tags=[t])
with patch.object(a,'profile',return_value=p),patch.object(a,'observe',side_effect=AssertionError):
    for tag,step,measures in [('A',0,[flow('step')]),('A',3,[flow('linear')]),('A',2,[column('flow')]),
                              ('B',2,[column('mean')]),('Other',1,[column('sum')]),('A',2,[])]:
        try:m.live_preview(measures,[machine(tag)],20,step)
        except a.ToolError:pass
        else:raise AssertionError('invalid live matrix accepted')
with patch.object(a,'profile',return_value=p),patch.object(a,'observe',side_effect=lambda p,k,q:dict(connection='connected',**q({}))),patch.object(a,'archive_index',return_value=(5000,{'A':(dict(state='indexed',first_ms=1000,last_ms=5000,type='REAL'),{})})),patch.object(a,'raw_points',return_value=(line,False)):
    result=m.live_preview([flow('linear')],[machine('A')],4,1)
    assert result['overall']['values']==[4] and len(result['intervals'])==4
    from openpyxl import load_workbook
    from io import BytesIO
    from base64 import b64decode
    from hashlib import sha256
    def workbook():
        files=m.live_preview([flow('linear')],[machine('A')],4,1,output='xlsx')['files']
        assert set(files)=={'xlsx'}
        raw=b64decode(files['xlsx']['base64'],validate=True)
        assert sha256(raw).hexdigest()==files['xlsx']['sha256']
        return load_workbook(BytesIO(raw))
    book=workbook()
    assert len(book.worksheets)==2 and book.worksheets[0]['B7'].value==4
    assert [book.worksheets[1].cell(i,3).value for i in range(5,10)]==[.5,1.5,1.5,.5,4]
    assert all(c.data_type!='f' for sheet in book for row in sheet for c in row)
    assert 'Runtime' in book.worksheets[0]['A3'].value and 'UTC' in book.worksheets[0]['A2'].value
    with patch.object(a,'observe',return_value=dict(connection='disconnected')):
        assert m.live_preview([flow('linear')],[machine('A')],4,1,output='both')==dict(connection='disconnected')
print('PASS inline matrix workbook, totals, no formulas, digest and no stale export on disconnect')
print('PASS shared integral engine, step and linear units, groups, invalid data, gaps, counter decreases and limits')
