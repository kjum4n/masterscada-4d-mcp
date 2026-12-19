from pathlib import Path
import asyncio,sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
from client import connect
import native_workspace as m
from existing_reports import Clause,schema
def contradiction(*tests):
    filters=[Clause(column='X',op=op,value=v) for op,v in tests]
    return m.filter_ranges(filters,{})[0]['contradiction']
assert contradiction(('EqualTo',4),('NotEqualTo',4))=='excluded_single_point'
assert contradiction(('GreaterThan',5),('LessThanOrEqualTo',5))=='open_single_point'
assert contradiction(('LessThan',3),('GreaterThan',4))=='reversed_bounds'
assert contradiction(('EqualTo',1),('EqualTo',0))=='reversed_bounds'
assert not contradiction(('GreaterThanOrEqualTo',3),('LessThanOrEqualTo',3),('NotEqualTo',4))
assert not contradiction(('NotEqualTo',3))
rev='a'*32
doc=dict(revision=rev,report=1,pages=1,components=[],variables=[dict(name='McpMin',editable=True,prompt=True,value='5')],
         sources=[dict(name='History',kind='MsArchiveSource',parameters=[],columns=[
            dict(name=k,link=i,type='Single',kind='MsArchiveBindedColumn',numeric=True) for i,k in enumerate(['X','Y'],1)])],
         bands=[dict(name='Samples',source='History',enabled=True,mode='And',filters=[
             dict(item='Expression',expression='(History.X > McpMin) && (History.X < 10) && (History.Y != 0)')])])
doc['schema_id']=schema(doc)
async def test():
    async with connect(profile='review') as (_,call):
        args=dict(expected_revision=rev,report=1,snapshot=doc,band='Samples')
        samples=[dict(X=6,Y=1),dict(X=5,Y=0),dict(X=11,Y=0),dict(Y=2),dict(X=None,Y=2)]
        result=await call('native_report_filter_review',**args,samples=samples)
        assert result['samples']==dict(total=5,matched=1,rejected=2,missing=2)
        assert [x['failed_rows'] for x in result['clauses']]==[1,1,2]
        changed=await call('native_report_filter_review',**args,overrides={'McpMin':11},samples=samples)
        assert changed['contradiction'] and not changed['default_contradiction']
        assert changed['samples']['matched']==0
        assert result==await call('native_report_filter_review',**args,samples=samples)
        await call('native_report_filter_review',**args,samples=[dict(Z=9)],error='unexpected column')
        await call('native_report_filter_review',**args,samples=[{}]*257,error='256 sample')
        await call('native_report_filter_review',**args,overrides={'McpOther':3},error='unknown filter parameter')
asyncio.run(test())
print('PASS MCP AND ranges, exclusive bounds, prompted defaults, missing values, overlapping exclusions and caps')
