"""Pasted engineering table and offline comparison via stdio."""
import asyncio
from client import connect
header='Имя канала\tРегион\tАдрес\tТип в устройстве\tТип в SCADA\tКомментарий\n'
source=header+'Уровень\tINPUT_REGISTERS\t48 (0x0030)\tFloat\tREAL\tОсновной\n'+\
'Давление\tINPUTS_REGISTERS\t0x32\tInt\tREAL\t"Текст\tс табуляцией"\n'
async def test():
    async with connect() as (_,call):
        async def read(text,**kw):
            return await call('modbus_table_review',text=text,**kw)
        first=await read(source)
        assert first['valid'] and len(first['ignored'])==2
        assert [x['address'] for x in first['rows']]==[48,50] and first['rows'][0]['data_type']=='REAL'
        assert not (await read(source.replace('0x0030','0x0031')))['valid']
        wrong=await read(source.replace('Float','INVALID'))
        assert wrong['rows'] is None and wrong['row_errors'][0]['row']==2
        assert not (await read(source.replace('Уровень','=SUM(1)')))['valid']
        await read(header.replace('Имя канала','Адрес'),error='missing or duplicate')
        second=await read('name\tregion\taddress\tdata_type\nуровень\tINPUT_REGISTERS\t52\tLREAL\nРегулятор\tINPUT_REGISTERS\t54\tUINT\n')
        assert not second['valid'] and second['audit']['counts']=={'overlap':1}
        result=await call('modbus_map_compare',before=first['rows'],after=second['rows'])
        assert result['added']==['Регулятор'] and result['removed']==['Давление']
        assert result['changed'][0]['changes']['width']==dict(before=2,after=4)
        assert result['after_counts']=={'overlap':1} and not result['valid']
        result=await call('modbus_map_compare',before=first['rows'],after=first['rows'][::-1])
        assert result['unchanged']==2 and result['valid'] and not result['changed']
        print('PASS pasted TSV, paired coordinates, incomplete rows, type widths, added, missing, changed and overlapping')
asyncio.run(test())
