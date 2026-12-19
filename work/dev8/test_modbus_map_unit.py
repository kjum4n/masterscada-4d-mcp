"""Offline engineering rows for one fictitious device. No hardware."""
import asyncio
from client import connect
def row(name,address,kind='WORD',region='HOLDING_REGISTERS'):
    return dict(name=name,region=region,address=address,data_type=kind)
rows=[row('Status',0),row('Flow','0x2','REAL'),row('Total',6,'LREAL'),
      row('Reserve','12'),row('Input',2,'DINT','INPUT_REGISTERS'),row('Flag',2,'BOOL','COILS'),
      row('Contact',2,'BOOL','DISCRETE_INPUTS')]
async def test():
    async with connect() as (_,call):
        async def check(items,**kw):return await call('modbus_map_check',rows=items,**kw)
        base=await check(rows,align32=True)
        assert base['valid'] and [x['width'] for x in base['rows']]==[1,2,4,1,2,1,1]
        assert base['rows'][2]['last']==9 and base['rows'][1]['hex_address']=='0x0002'
        assert not (await check(rows+[row('Outside',65534,'LINT')]))['valid']
        assert (await check(rows+[row('Last','0xFFFF')]))['valid']
        assert (await check(rows+[row('Overlay',2,'REAL')]))['counts']==dict(overlap=1)
        await check([row('Alias',0),row('alias',4)],error='duplicate channel')
        await check([row('B',0,'BOOL')],error='incompatible type')
        await check([row('Bad','100(0x65)')],error='DEC or 0xHEX')
        async def move(names,mode,**kw):
            return await call('modbus_readdress_preview',rows=rows,selected=names,mode=mode,**kw)
        change=await move(['Status','Flow','Total'],'pack',start=0,align32=True)
        assert change['after']['valid'] and not change['saved']
        assert change['changes']==[dict(name='Total',before=6,after=4)]
        assert await check(change['proposed'],align32=True)==change['after']
        blocked=await move(['Flow'],'add',delta=9)
        assert blocked['proposed'] is None and blocked['after']['issues'][0]['name']=='Reserve'
        assert (await move(['Status'],'add',delta=-1))['after']['counts']==dict(out_of_range=1)
        align=await move(['Flow'],'add',delta=1,align32=True)
        assert align['after']['counts']==dict(unaligned_32=1) and align['proposed'] is None
        stride=await move(['Total','Flow'],'stride',start='0x10',step=4)
        assert [x['after'] for x in stride['changes']]==[16,20]
        await move(['Flag','Input'],'pack',start=1,error='one region')
        await move(['Status'],'stride',start=1,step=0,error='positive step')
        await move(['Status'],'add',delta=1,step=3,error='only delta')
        conflicts=await check([row('X'+str(i),1,'LREAL') for i in range(21)])
        assert conflicts['issues_truncated'] and conflicts['counts']['overlap']==210
        print('PASS stdio Modbus widths, regions, alignment, bounds, unselected collisions and three group operations')
asyncio.run(test())
