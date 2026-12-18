"""Synthetic parser, generator, checker and MCP schema tests. Never start Runtime."""
from pathlib import Path
import asyncio,json,sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
from client import connect
import demo_st as st

def reject(fn):
    try:fn()
    except (ValueError,st.ToolError):return
    raise AssertionError('unexpectedly accepted')

channels=json.loads(Path(__file__).with_name('st_channels.json').read_bytes())
channels_spec=st.Program.model_validate(channels['spec'])
st.requests(channels_spec,[st.Frame.model_validate(f) for f in channels['frames']])
large=channels_spec.model_copy(deep=True)
fb=large.definitions[0]
fb.blocks=[st.Instance(name=f'Delay{i}',type='TON') for i in range(16)]
fb.body=''.join(f'Delay{i}(IN := Сигнал, PT := T#1s);' for i in range(16))+'Готов := Delay0.Q;'
large.blocks=[st.Instance(name=f'Instance{i}',type=fb.name) for i in range(8)]
large.body=''.join(f'Instance{i}(Сигнал := ВходА);' for i in range(8))+'ГотовА := Instance0.Готов; ГотовБ := TRUE; Значение := Уставка;'
reject(lambda:st.requests(large))
data=st.catalog()['example']
spec=st.Program.model_validate(data['spec'])
frames=[st.Frame.model_validate(f) for f in data['frames']]
plan=st.requests(spec)
assert len(plan[1]['unit']['blocks'])==10 and len(st.STANDARD)==9
test=st.requests(spec,frames)
assert test[1]['unit']['body'].endswith(plan[1]['unit']['body'])
assert 'ScanNo' in test[1]['unit']['body'] and 'ScanNo' not in plan[1]['unit']['body']
assert {p['name'] for p in test[0]['parameters']}.isdisjoint(['PulseIn','ResetIn','InitValue'])
assert 'PulseIn' in {p['name'] for p in plan[0]['parameters']}
for prefix in ['PulseIn := TRUE;', 'TotalScans := X;', 'CountReached := RiseA.ClK;',
               'TotalScans := 1 / 0;', 'TotalScans := 1 MOD Level;', 'FOR i := 0 TO 1 DO END_FOR;',
               'VAR_GLOBAL X:INT; END_VAR', 'Level := SystemRoot.X;', 'ADR(Level);',
               'Level := 1; (*','IF TRUE THEN END_IF;', 'ScanNo := 7;', 'RiseA(CLK := TRUE);']:
    reject(lambda:st.requests(spec.model_copy(update={'body':prefix+spec.body})))
for lhs,rhs in [('CLK := PulseIn','CLK := 1.75'),('IF BothOk THEN','IF Level THEN'),
                ('Level := 1;', 'Level := TRUE;'),('Level := 1;', 'Level := 1.75;'),
                ('BothOk := BothA.Agreed;', 'BothOk := 12 AND TRUE;'),
                ('Level := 1;', 'Level := 1.5 MOD 2;'),('Level := 1;', 'Level := 9999999999;')]:
    assert lhs in spec.body
    reject(lambda:st.requests(spec.model_copy(update={'body':spec.body.replace(lhs,rhs)})))
st.requests(spec.model_copy(update={'body':spec.body.replace('IF BothOk THEN','IF NOT BothOk AND (Level + 1 > 0) THEN')}))
for text in ['T#0ms','T#601s','T#-300ms','PT','T#100ms); SYS(']:
    reject(lambda:st.requests(spec.model_copy(update={'body':spec.body.replace('T#300ms',text)})))
for bad in ['TOn','WHILE','DWORD','x;xx','abc.def','ScanNo','_X','abc\n','а'*41]:
    reject(lambda:st.identifier(bad))
for typ,value in [('BOOL',1),('INT',True),('DINT',2147483648),('INT',32768),('INT',-32769),('REAL',float('nan'))]:
    reject(lambda:st.number(typ,value))
assert st.number('DINT',-2147483648)==-2147483648
assert st.number('INT',-32768)==-32768
bad=spec.model_copy(deep=True)
bad.definitions[0].blocks=[st.Instance(name='rec',type='DualCheck')]
reject(lambda:st.requests(bad))
bad=spec.model_copy(deep=True)
bad.variables[1].name='PULSEIN'
reject(lambda:st.requests(bad))
for seq in [[],frames*2,[st.Frame(scan=30,inputs={'PulseIn':True})],
            [st.Frame(scan=30,expect={'Level':True})],[st.Frame(scan=30,expect={'InitValue':7})],
            [st.Frame(scan=30,expect={'PulseIn':False})]]:
    reject(lambda:st.requests(spec,seq))
for scan in [True,24,401,30.5]:
    reject(lambda:st.Frame(scan=scan))
rows=[dict(ScanNo=f.scan,**f.expect) for f in frames]
assert st.evaluate(spec,frames,rows)['passed']
assert not st.evaluate(spec,frames,rows[1:])['passed']
rows[0]['ResetWins']=0
assert not st.evaluate(spec,frames,rows)['passed']
rows[0]['ResetWins']=True
assert not st.evaluate(spec,frames,rows)['passed']
history={'first':dict(st_spec=spec.model_dump(),content_id=st.digest(plan),parent='baseline'),
         'undo':dict(parent='first',restored_from='baseline'),'redo':dict(parent='undo',restored_from='first')}
assert not st.registry(history,'undo') and st.registry(history,'redo')['STBENCH']==spec
history['first']['content_id']='f'*64
reject(lambda:st.registry(history,'first'))

async def check():
    async with connect() as (session,call):
        assert len([t for t in (await session.list_tools()).tools if t.name.startswith('demo_st_')])==6
        assert (await call('demo_st_catalog'))['example']==data
        await call('demo_st_test',owner=spec.owner,expected_revision='baseline',frames=data['frames'],error='Runtime disabled')
asyncio.run(check())
print('ST subset, native blocks, guards, registry, observations and stdio OK')