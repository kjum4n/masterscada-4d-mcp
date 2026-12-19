"""Check creation and readback contracts without SDK or Runtime."""
import sys,asyncio
from pathlib import Path
from client import connect
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import native_design as d
a=dict(name='PressureLow',message='Low pressure',severity=5,source=42)
meta=dict(name=a['name'],message=a['message'],severity=5,id=2,owner=3,providers=[dict(id=42,parent=3)],
          dynamic_message=False,dynamic_severity=False)
def verify(**overrides):
    return d.verify_alarms([a],[dict(created=True,alarm=dict(meta,**overrides))])
assert verify()==[meta]
for patch in [dict(owner=4),dict(severity=7),dict(dynamic_message=True),dict(providers=[]),dict(name='x')]:
    try:verify(**patch)
    except d.p.ToolError:pass
    else:raise AssertionError('invalid alarm readback')
async def check():
    async with connect() as (_,call):
        for args,why in [([a,a],'duplicate local alarm'),([dict(a,message='{formula}')],'plain alarm'),
                         ([dict(a,name='bad.path')],'local alarm name')]:
            await call('native_alarm_create_plan',expected_revision='a'*32,definitions=args,error=why)
        await call('native_alarm_bindings',expected_revision='a'*32,ids=[1,1],error='duplicate')
asyncio.run(check())
print('PASS alarm input guards, names, fixed messages, ownership and mismatched providers')
