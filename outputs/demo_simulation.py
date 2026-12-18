"""Bounded generator for an isolated Examples bench. No caller-provided code or addresses."""
import hashlib,json
from pathlib import Path

def recipe(pumps=3,travel=20,feedback=3,*,exercise=False):
    if any(type(x)!=int for x in (pumps,travel,feedback)) or not 1<=pumps<=3 or travel not in (10,20,25,50) or not 1<=feedback<=8:
        raise ValueError('Use 1..3 pumps, 10/20/25/50 travel scans and 1..8 feedback scans')
    pins={}
    def declare(names,role='internal',typ='BOOL'):
        for name in names.split():
            assert name not in pins,name
            pins[name]=dict(name=name,type=typ,value=role)
    objs=[f'P{i}' for i in range(1,pumps+1)]
    declare('ScanNo ModeNo','output','INT')
    declare('IsAuto IsRemote IsLocal IsOffline Demand','output')
    declare('OldMode','internal','INT')
    declare('FirstScan ChangeMode AutoEdge AutoDown')
    commands=['Auto','Remote','Local','Offline','Request','Cancel','Reset','Halt']
    for k in objs+['V']:
        commands.extend(k+suffix for suffix in ('Remote','Local','Stop','Fault','Repair'))
        declare(f'{k}Fault {k}Alarm','output')
        declare(f'{k}Wait','internal','INT')
        if k!='V':
            declare(f'{k}Run {k}Fb','output')
            declare(f'{k}Lag','internal','INT')
        else:
            commands.extend(['VShut','VLocalShut'])
            declare('VPos','output','INT')
            declare('VOpen VClosed VFwd VRev','output')
    for c in commands:
        declare('Cmd'+c,'input')
        declare(f'Edge{c} Last{c}')
    st=['(* MasterSCADA MCP / isolated training bench *)',
        'IF NOT FirstScan THEN ModeNo := 1; FirstScan := TRUE; END_IF;',
        'IF ScanNo < 30000 THEN ScanNo := ScanNo + 1; ELSE ScanNo := 0; END_IF;']
    steps=[]
    def event(scan,*buttons):
        steps.append((scan,list(buttons)))
    # Exerciser drives only the internal edge inputs in a disposable build.
    def group(*suffix):return [k+s for k in objs+['V'] for s in suffix]
    b=35
    gap=feedback+6
    def send(label,wait,*cmds):
        nonlocal b
        event(b,*cmds)
        checks[label]=[b,b+wait-1]
        b+=wait
    checks={}
    send('remote_denied_local',5,*group('Local'))
    send('remote_start',min(gap,travel-1),*group('Remote'))
    send('remote_stop',6,*group('Stop'))
    send('local',5,'Local')
    send('local_denied_remote',5,*group('Remote'))
    send('local_start',travel+gap,*group('Local'))
    send('local_close',travel+3,'VLocalShut',*(k+'Stop' for k in objs))
    send('offline',5,'Offline')
    send('offline_inhibit',6,*group('Local','Remote'),'Request')
    send('auto',5,'Auto')
    send('auto_inhibit',5,*group('Local','Remote'))
    send('auto_run',4,'Request')
    send('reset_while_moving',travel+gap-4,'Reset')
    send('reset_healthy',5,'Reset')
    send('auto_stop',travel+4,'Cancel')
    send('remote',5,'Remote')
    send('fault_inject',4,*group('Fault'))
    send('fault_trip',gap+7,*group('Remote'))
    send('reset_inhibited',5,'Reset')
    send('clear_cause',5,*group('Repair'))
    send('reset',6,'Reset')
    send('restart',gap,*(k+'Remote' for k in objs))
    send('offline_running',6,'Offline')
    send('remote_return',6,'Remote')
    send('conflict',6,'VRemote','VShut',*(k+s for k in objs for s in ('Remote','Stop')))
    send('start_before_loss',gap,*(k+'Remote' for k in objs))
    send('move_before_loss',4,'VRemote')
    send('feedback_loss',gap+6,*group('Fault'))
    send('repair_again',5,*group('Repair'))
    send('final_reset',5,'Reset')
    send('finish',5,'Halt')
    for c in commands:
        if exercise:
            guard=' OR '.join(f'(ScanNo = {t})' for t,buttons in steps if c in buttons) or 'FALSE'
        else:
            guard='Cmd'+c
        st.append(f'Edge{c} := ({guard}) AND NOT Last{c}; Last{c} := ({guard});')
    st.append("""OldMode := ModeNo;
IF EdgeOffline THEN ModeNo := 3;
ELSIF EdgeLocal THEN ModeNo := 2;
ELSIF EdgeRemote THEN ModeNo := 1;
ELSIF EdgeAuto THEN ModeNo := 0;
END_IF;
ChangeMode := OldMode <> ModeNo;
IsAuto := ModeNo = 0; IsRemote := ModeNo = 1;
IsLocal := ModeNo = 2; IsOffline := ModeNo = 3;
AutoEdge := NOT EdgeReset AND IsAuto AND EdgeRequest AND NOT Demand AND NOT ChangeMode;
AutoDown := IsAuto AND EdgeCancel AND Demand;
IF EdgeHalt OR ChangeMode OR AutoDown OR NOT IsAuto THEN
    Demand := FALSE; AutoEdge := FALSE;
ELSIF AutoEdge THEN Demand := TRUE;
END_IF;""")
    for k in objs+['V']:
        st.append(f"""IF Edge{k}Fault THEN {k}Fault := TRUE;
ELSIF Edge{k}Repair THEN {k}Fault := FALSE; END_IF;
IF EdgeReset AND {k}Alarm AND NOT {k}Fault THEN {k}Alarm := FALSE; {k}Wait := 0; END_IF;""")
        halt=f'EdgeHalt OR IsOffline OR ChangeMode OR Edge{k}Stop OR {k}Alarm'
        start=f'NOT EdgeReset AND ((IsRemote AND Edge{k}Remote) OR (IsLocal AND Edge{k}Local) OR AutoEdge)'
        if k!='V':
            st.append(f"""IF {halt} OR AutoDown THEN {k}Run := FALSE;
ELSIF {start} THEN {k}Run := TRUE; END_IF;
IF {k}Run THEN
    IF {k}Lag < {feedback} THEN {k}Lag := {k}Lag + 1;
    ELSE {k}Fb := NOT {k}Fault; END_IF;
    IF {k}Fault THEN {k}Fb := FALSE; END_IF;
    IF {k}Fb THEN {k}Wait := 0;
    ELSE {k}Wait := {k}Wait + 1; END_IF;
    IF {k}Wait >= {feedback+4} THEN {k}Alarm := TRUE; {k}Run := FALSE; END_IF;
END_IF;
IF NOT {k}Run THEN {k}Lag := 0; {k}Wait := 0; {k}Fb := FALSE; END_IF;""")
        else:
            shut='NOT EdgeReset AND ((IsRemote AND EdgeVShut) OR (IsLocal AND EdgeVLocalShut) OR AutoDown)'
            st.append(f"""IF {halt} OR ({start} AND {shut}) THEN VFwd := FALSE; VRev := FALSE;
ELSIF {start} THEN VFwd := TRUE; VRev := FALSE;
ELSIF {shut} THEN VRev := TRUE; VFwd := FALSE; END_IF;
IF VPos >= 100 THEN VFwd := FALSE; END_IF;
IF VPos <= 0 THEN VRev := FALSE; END_IF;
IF (VFwd OR VRev) AND VFault THEN
    VWait := VWait + 1;
    IF VWait >= 6 THEN VAlarm := TRUE; VFwd := FALSE; VRev := FALSE; END_IF;
ELSE
    VWait := 0;
    IF VFwd THEN VPos := VPos + {100//travel};
    ELSIF VRev THEN VPos := VPos - {100//travel}; END_IF;
END_IF;
IF VPos >= 100 THEN VPos := 100; VFwd := FALSE; END_IF;
IF VPos <= 0 THEN VPos := 0; VRev := FALSE; END_IF;
VOpen := VPos = 100; VClosed := VPos = 0;""")
    params=[dict(name=n,type=d['type'],value='False' if d['type']=='BOOL' else '0') for n,d in pins.items() if d['value']!='internal']
    req=[dict(op='isolate_example'),dict(op='object',parent=[],name='Стенд',parameters=params),
         dict(op='sim',parameters=list(pins.values()),algorithm='\n'.join(st))]
    req+=screen(objs,exercise)
    return dict(steps=req),checks

def screen(objs,exercise):
    el=[];cmd=[];links=[]
    base=['Стенд']
    nav=dict(parent=base,name='Имитатор')
    dark='#FF142D43';ink='#FF16344C';white='#FFFFFFFF';pale='#FFE9F1F6';teal='#FF00786E';red='#FFB93647';blue='#FF245682'
    def item(name,x,y,w,h,caption,fill=white,color=ink,size=18,kind='Текст'):
        el.append(dict(name=name,kind=kind,x=x,y=y,width=w,height=h,text=caption,fill=fill,color=color,font_size=size))
    def button(key,x,y,w,caption,fill=blue):
        item('Btn'+key,x,y,w,43,caption,fill,white,17,'Кнопка')
        cmd.append(dict(element='Btn'+key,target=base+['Cmd'+key]))
    def indicator(key,x,y,w,caption,fill=teal):
        item('Led'+key,x,y,w,35,caption,fill,white,17)
        links.append(dict(element='Led'+key,source=base+[key],property='visible'))
    def value(key,x,y,w):
        item('Val'+key,x,y,w,35,'0',pale,ink,22)
        links.append(dict(element='Val'+key,source=base+[key],property='text'))
    item('Header',0,0,1280,64,'MCP    /    ИМИТАЦИЯ БЕЗ ПЛК     •     '+('АВТОТЕСТ' if exercise else 'НАСОСНАЯ СТАНЦИЯ'),dark,white,24)
    for j,m in enumerate(['Auto','Remote','Local','Offline']):
        x=20+146*j
        button(m,x,82,138,m,blue)
        indicator('Is'+m,x,131,138,'Выбран',teal if j!=3 else red)
    button('Request',628,82,150,'Запрос Auto',teal)
    button('Cancel',786,82,142,'Снять запрос')
    indicator('Demand',628,131,300,'Есть запрос Auto')
    button('Reset',944,82,146,'Сброс аварий')
    button('Halt',1098,82,162,'Стоп всех',red)
    item('ModeCaption',944,131,96,35,'Режим',pale)
    value('ModeNo',1042,131,54)
    item('TickTitle',1100,131,70,35,'Цикл',pale)
    value('ScanNo',1172,131,88)
    for j,k in enumerate(objs+['V']):
        x=20+j*312
        v=k=='V'
        item('Title'+k,x,188,302,50,'Задвижка 01' if v else f'Насос 0{j+1}',dark,white,21)
        if v:
            indicator('VClosed',x,246,148,'Закрыта')
            indicator('VOpen',x+154,246,148,'Открыта')
            indicator('VFwd',x,288,148,'Открытие',blue)
            indicator('VRev',x+154,288,148,'Закрытие',blue)
            item('Position',x,330,205,35,'Положение, %',pale)
            value('VPos',x+210,330,92)
        else:
            indicator(k+'Run',x,246,302,'Выход включён')
            indicator(k+'Fb',x,288,302,'Есть обратная связь')
            item('Desc'+k,x,330,302,35,'Обратная связь с задержкой',pale,ink,16)
        indicator(k+'Fault',x,372,302,'Заклинивание' if v else 'Потеря обратной связи','#FF9A5005')
        indicator(k+'Alarm',x,414,302,'АВАРИЯ',red)
        for n,suffix,title in [(0,'Remote','Дистанционно'),(1,'Local','РМУ')]:
            y=463+54*n
            button(k+suffix,x,y,147 if v else 302,('Откр. ' if v else 'Пуск   /   ')+('ДУ' if v and n==0 else title),teal if not n else blue)
            if v:button('VShut' if n==0 else 'VLocalShut',x+154,y,148,'Закр. '+('ДУ' if not n else 'РМУ'),teal if not n else blue)
        button(k+'Stop',x,571,302,'Стоп',red)
        button(k+'Fault',x,631,147,'Внести отказ','#FF9A5005')
        button(k+'Repair',x+154,631,148,'Устранить')
    item('Legend',20,700,1238,48,'0  Auto — по запросу      /      1  Remote — ДУ      /      2  Local — РМУ      /      3  Offline — блокировка',dark,white,18)
    return [dict(op='screen',**nav,width=1280,height=768,background=pale,elements=el),dict(op='bind',**nav,bindings=links),
            dict(op='sim_buttons',**nav,commands=cmd),dict(op='startup',**nav)]



def _id(data):
    return hashlib.sha256(json.dumps(data,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def simulation(store,action,expected,plan_id=None,pumps=3,travel=20,feedback=3):
    from mcp.server.mcpserver.exceptions import ToolError
    import os
    from contextlib import ExitStack
    with store.editor_lock():
        rev,source,base=store.require_current(expected)
        baseline,seed=store.checked('baseline')
        options=dict(pumps=pumps,travel=travel,feedback=feedback)
        if action in ('test','verify'):
            if not base.get('simulation'):raise ToolError('Select a committed simulation revision')
            options=base['simulation']
        req,phases=recipe(**options)
        steps=req['steps']
        content=_id(req)
        token=_id([store.VERSION,rev,base['sha256'],content])
        same=base.get('simulation')==options and base.get('content_id')==content
        if not same and base['sha256']!=seed['sha256']:
            raise ToolError('Use a fresh Examples baseline. Existing screens are never replaced.')
        if action=='apply' and token!=plan_id:raise ToolError('Simulation plan mismatch')
        summary=dict(revision=rev,plan_id=token,content_id=content,options=options,
                     modes=['Auto','Remote','Local','Offline'],commands=len(steps[5]['commands']),
                     indicators=len(steps[4]['bindings']),elements=len(steps[3]['elements']),
                     startup='Стенд / Имитатор',changes=[] if same else ['isolate_example','object','program_st','screen','bind','commands','startup'],
                     scan_units=True,phases=len(phases))
        if action=='plan':return dict(summary,status='preview',compiled=False)
        if action=='test':
            if not same or os.environ.get('MS4D_TRUSTED_TEST_HOST')!='1':
                raise ToolError('Runtime disabled. Requires a verified simulation and MS4D_TRUSTED_TEST_HOST=1 on an isolated trusted bench.')
            # Never run a user revision. Rebuild the fixture with deterministic stimuli.
            req,phases=recipe(**options,exercise=True)
            source,base=baseline,seed
        if action=='apply' and same:return dict(summary,status='unchanged')
        with ExitStack() as stack:
            stage=stack.enter_context(store.stage_from(source,base['sha256']))
            if action!='verify':store.invoke(stage.name,'apply',req)
            saved=store.invoke(stage.name,'verify',req)
            if saved['changed']:raise ToolError('Unexpected changes during verification')
            scratch=stage
            if action=='apply':
                ready=store.folder_for(stage.name)
                scratch=stack.enter_context(store.stage_from(ready,store.digest(ready)))
            compiled=store.invoke(scratch.name,'compile',dict(steps=[]))
            folder=Path(compiled['FolderPath']).resolve()
            if (not folder.is_relative_to(scratch) or not compiled['compiled'] or not compiled['ImitationMode']
                or compiled['HasWarnings']):raise ToolError('Expected a clean imitation build')
            info=json.loads((folder/'cfg/ProjInfo.json').read_bytes())
            if info['ProjectName']!='Examples' or info['ProjectId']!=store.DEMO_GUID or str(info['OptionsParametersInfo']['PLCConnectionsLimit'])!='0':
                raise ToolError('Unexpected controller configuration')
            raw=(folder/'htdocs/generated/links.js').read_text(encoding='utf8').split('this.windows =')[1].strip()
            bindings=json.JSONDecoder().raw_decode(raw)[0][str(saved['results'][3]['id'])]
            ids={r['name']:r['id'] for r in saved['results'][1]['parameters']}
            outputs=[[ids[v['name']],v['name'],v['type']] for v in req['steps'][1]['parameters'] if not v['name'].startswith('Cmd')]
            expected_wires=set()
            for key,rows in [('bindings',saved['results'][4]['bindings']),('commands',saved['results'][5]['commands'])]:
                for row in rows:
                    if key=='bindings':expected_wires.add((row['signal_id'],row['element_id']))
                    else:expected_wires.add((row['button_id'],row['target_id']))
            if (len(bindings)!=len(ids) or any(len(w['Targets'])!=1 for w in bindings) or
                {(int(w['Source']['ItemId']),int(w['Targets'][0]['ItemId'])) for w in bindings}!=expected_wires):
                raise ToolError('Compiled HMI connection mismatch')
            summary.update(compiled=True,warnings=False,program_id=saved['results'][2]['program_id'],
                           verified_wires=len(bindings),version=info['VersionEditsInfo']['ProjectVersion'])
            if action=='test':
                if __package__:from .demo_bench import run
                else:from demo_bench import run
                report=run(store,folder,outputs,phases,options)
                store.require_current(rev)
                return dict(summary,status='passed' if report['passed'] else 'failed',runtime=report)
            if action=='verify':return dict(summary,status='verified')
            if action!='apply':raise ToolError('Unknown simulation action')
            snapshot=store.folder_for(stage.name)
            store.publish(stage,base,'apply',verified_hash=store.digest(snapshot),simulation=options,content_id=content,plan_id=token)
            summary.update(previous=rev,revision=stage.name)
            return dict(summary,status='created')
