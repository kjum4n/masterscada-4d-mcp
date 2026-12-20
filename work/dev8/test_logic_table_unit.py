"""Standalone table checker runs through stdio without an editor copy."""
import asyncio
from itertools import product
from client import connect

async def main():
    rows=[dict(inputs={'InputA':a,'InputB':b},previous=q,expected=(a or q) and not b,
               prepare_scan=10*i+1,check_scan=10*i+6)
          for i,(a,b,q) in enumerate(product([False,True],repeat=3))]
    rules=[dict(label='Запрет',inputs={'InputB':True},expected=False),
           dict(label='Включение',inputs={'InputA':True,'InputB':False},expected=True),
           dict(label='Удержание',inputs={'InputB':False},previous=True,expected=True),
           dict(label='Покой',inputs={'InputA':False,'InputB':False},previous=False,expected=False)]
    async with connect(profile='review') as (_,call):
        async def check(data=rows,conditions=rules,**opts):
            return await call('logic_table_check',vectors=data,rules=conditions,**opts)
        ok=await check()
        assert ok['passed'] and ok['covered']==8 and ok['rules'][0]['matched']==4
        assert ok['rules'][1]['exclusive']==1
        partial=await check(conditions=rules[:1])
        assert not partial['passed'] and partial['consistent'] and partial['uncovered']==[1,2,5,6]
        changed=await check(data=[dict(rows[0],expected=True)]+rows[1:])
        assert changed['violations']==[dict(row=1,rules=[4])] and not changed['passed']
        conflict=await check(conditions=rules+[dict(label='Противоречие',inputs={'InputB':True},expected=True)])
        assert len(conflict['conflicts'])==4 and not conflict['consistent'] and not conflict['violations']
        await check(data=rows[1:],error='complete Boolean table')
        await check(data=rows[1:]+[rows[1]],error='duplicate table row')
        await check(conditions=rules*2,error='unique rule')
        await check(conditions=[dict(rules[0],inputs={'Unknown':True})],error='unknown condition')
        await check(data=[dict(rows[0],previous=None)]+rows[1:],error='complete Boolean table')
        await check(data=[dict(rows[0],expected=1)]+rows[1:],error='expected')
        await check(data=[dict(inputs={'a':v},expected=v) for v in (False,True)],
                    conditions=[dict(label='old',previous=True,expected=False)],error='unknown condition')

asyncio.run(main())
print('PASS static table coverage, conflicting rules, disagreements, omissions and duplicate rows via stdio')
