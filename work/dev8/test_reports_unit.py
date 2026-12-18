"""Bounded reading sheets and stdio without any editor installation."""
import asyncio,json,sys
from pathlib import Path
from xml.etree import ElementTree as ET
from copy import deepcopy
from client import connect
from smoke import verify_tools
here=Path(__file__).resolve().parent
sys.path.insert(0,str(here.parents[1]/'outputs'))
import demo_reports as r

def reject(fn):
    try:fn()
    except (r.ToolError,ValueError):return
    raise AssertionError('unsafe or invalid sheet accepted')

example=json.loads((here/'report_example.json').read_bytes())
spec=example['sheet']
sheet=r.Sheet.model_validate(spec)
values=example['values']
assert r.validate(sheet)==spec
assert ET.fromstring(r.preview(sheet,None)['svg']).tag.endswith('svg')
assert '4,25' in r.preview(sheet,values)['svg']
for value in ([],[1,1,3],[True,False,27],[float('inf'),True,0],[1e13,True,0]):
    reject(lambda:r.samples(sheet,value))
for change in [
    lambda s:s.update(title='{DateTime.Now}'),
    lambda s:s.update(subtitle='bad\ntext'),
    lambda s:s.update(sql='select'),
    lambda s:s['rows'][0].update(label='<b>'),
    lambda s:s['rows'][0].update(unit='{v}'),
    lambda s:s['rows'][0].update(source=['..','tag']),
    lambda s:s['rows'][0].update(decimals=True),
    lambda s:s['rows'][0].update(decimals=7),
    lambda s:s['rows'].append(s['rows'][0]),
    lambda s:s.update(rows=[]),
    lambda s:s.update(rows=s['rows']*7)]:
    data=deepcopy(spec)
    change(data)
    reject(lambda:r.validate(r.Sheet.model_validate(data)))

# Compare a synthetic compiler artifact with editor evidence. No Stimulsoft installation.
def cell(k,v):
    return dict(Name=k,Ident='StiText',Text=dict(Value=v))
items=[cell('Title','A'),cell('Subtitle',''),cell('LabelValue01','Power'),cell('UnitValue01','MW'),
       dict(cell('ReadingValue01','{Inputs.Value01}'),TextFormat=dict(Ident='StiNumberFormatService',DecimalDigits=1,UseLocalSetting=False))]
proof=dict(id=1,name='Test',cells=5,sheet=dict(title='A',subtitle='',rows=[dict(label='Power',unit='MW',decimals=1)]),
           bindings=[dict(column='Value01',parameter_id=23,expression='{Inputs.Value01}')])
column=dict(Name='Value01',Scada={'Ref':'23'})
ds=dict(Name='Inputs',Ident='ScadaVariableSource',Columns={'0':column})
template=dict(ReportDescription='MCP.Readings.v1',CalculationMode='Interpretation',Dictionary=dict(DataSources={'0':ds}),
              Pages={'0':dict(Components={str(i):v for i,v in enumerate(items)})})
verify=lambda:r.check_template(json.dumps(template).encode(),proof)
assert verify()['checked_links']==1
for obj,key,value in [(column['Scada'],'Ref','24'),(items[4]['Text'],'Value','{Inputs.Value02}'),
                     (items[4]['TextFormat'],'DecimalDigits',3),(items[0]['Text'],'Value','B'),
                     (template,'CalculationMode','Compilation')]:
    original=obj[key]
    obj[key]=value
    reject(verify)
    obj[key]=original

async def main():
    async with connect() as (session,call):
        verify_tools((await session.list_tools()).tools)
        assert (await call('demo_report_preview',sheet=spec))['mode']=='fields'
        assert (await call('demo_report_preview',sheet=spec,values=values))['rows']==3
        await call('demo_report_pdf',sheet=spec,values=[False],error='one test value')
        await call('demo_report_plan',expected_revision='baseline',name='Sheet',parent=['..'],sheet=spec,error='invalid object')
        await call('demo_report_list',parent=['Unit'],expected_revision='baseline',error='Prepare the isolated')
asyncio.run(main())
print('PASS: reading sheets, bounds, expressions, sample types and stdio')
