"""Single-session, read-only verification of an installed offline Examples MCP package."""
import argparse,asyncio,hashlib,json,sys
from collections import Counter
from pathlib import Path

READ=set("""archive_instance_preflight archive_event_repeats workflow_guide archive_group_duty archive_pair_review native_instance_link_review archive_find logic_table_check native_logic_trace archive_flow_split archive_overview native_pen_axis_preview archive_event_thresholds archive_instance_verify bench_preflight archive_duty_report native_sequence_plan native_logic_compare native_logic_vectors native_diagram_compare archive_event_report native_screen_route_diff native_screen_owner_check archive_trend_set archive_event_context archive_event_journal archive_event_cycles archive_signal_review archive_instance_matrix runtime_quality_review native_instance_archive_map native_screen_report_check runtime_archive_range runtime_state_summary native_archive_template_plan runtime_archive_paths native_instance_link_plan native_template_archive_plan native_template_archives native_equipment_panel_plan native_journal_review runtime_alarm_journal native_instance_settings_preview address_map_review native_modbus_map native_report_processing_check runtime_matrix_preview runtime_change_preview runtime_period_preview native_pen_theme runtime_trend_table runtime_alarm_repeats runtime_trend_compare native_popup_routes runtime_filter_preview native_report_filter_review native_screen_pattern_preview native_screen_pair_suggest native_screen_grid_preview native_screen_layout_review runtime_counter_review runtime_feedback_review runtime_archive_check runtime_alarm_check runtime_event_archive_state runtime_alarm_cycles native_trend_review native_pen_style_preview modbus_map_compare modbus_table_review modbus_readdress_preview modbus_map_check native_analog_template_preview runtime_scale_check native_analog_scale_plan native_analog_scales runtime_scale_read runtime_task_statistics runtime_threshold_review runtime_archive_compare native_report_rewire_plan native_report_binding_check native_screen_template_check native_display_swap_plan runtime_archive_totals runtime_event_context runtime_alarm_summary native_alarm_create_plan native_alarm_bindings native_archive_coverage native_signal_archive_plan native_signal_archives runtime_alarm_history runtime_metrics runtime_trend_set runtime_archive_catalog runtime_observation_review native_screen_bindings native_report_template_preview native_report_reference_check runtime_trend_review runtime_history_page runtime_alarm_trace runtime_watch runtime_status runtime_read runtime_active_alarms runtime_history native_pen_resize_plan native_design_journal native_pen_preview native_trend_pens native_trend_swap native_address_preview native_design_layout native_design_compare native_design_read native_design_schema native_design_catalog native_design_plan native_history native_restore_plan native_report_compare native_report_batch_plan native_project_scan native_signal_impact native_report_audit native_report_replace_preview native_report_read native_report_template native_report_edit_plan native_matrix_plan native_matrix_read archive_matrix report_schedule_plan report_schedule_status native_report_catalog native_report_sources native_period_plan native_period_read archive_items archive_period demo_report_preview demo_report_list demo_report_read demo_report_plan native_equipment_screen native_object_library native_object_plan native_dependencies native_enum_plan native_library native_library_browse native_algorithm_read native_algorithm_diagnose native_algorithm_plan native_layout_plan native_patch_plan native_programs native_read native_edit_plan demo_block_create_plan demo_block_list demo_block_patch_plan demo_diagram_preview demo_diagram_catalog demo_fbd_plan demo_lad_plan demo_diagram_inspect demo_diagram_verify demo_st_catalog demo_st_plan demo_st_inspect demo_st_verify demo_simulation_plan demo_simulation_verify project_info find_objects object_links fb_summary fb_objects fb_object
demo_doctor demo_scenarios demo_preview_screen demo_history demo_status demo_validate_steps
demo_check_screen demo_screen demo_trace demo_equipment_io demo_lint demo_revision demo_diff
demo_overview demo_find demo_inspect demo_connections demo_export""".split())
OTHER=set("""archive_group_export archive_flow_export archive_duty_export native_sequence_test archive_event_export native_archive_template_apply native_instance_link_apply native_template_archive_apply native_equipment_panel_apply native_template_defaults_apply native_template_defaults_plan native_report_flow_apply native_report_flow_plan native_analog_scale_apply native_report_rewire_apply native_display_swap_apply native_alarm_create_apply native_signal_archive_apply native_pen_resize_apply native_alarm_test native_design_apply native_design_test native_restore_apply native_report_batch_apply native_snapshot_export native_report_edit_apply native_report_filter_test native_matrix_apply native_matrix_test archive_matrix_export report_schedule_enable report_schedule_disable report_schedule_run_due native_period_apply native_period_test archive_export demo_report_apply demo_report_pdf native_equipment_test native_object_apply native_aggregate_test native_timer_test native_bit_test native_enum_apply native_algorithm_apply native_program_test native_patch_apply native_patch_test native_edit_apply native_logic_test demo_block_patch_apply demo_diagram_apply demo_diagram_test demo_st_apply demo_st_test demo_simulation_apply demo_simulation_test demo_plan_scenario demo_apply_scenario demo_plan demo_rollback demo_compile
demo_create_object demo_create_parameter demo_create_group demo_link_parameters demo_create_instance
demo_create_screen demo_bind_graphics demo_bind_commands demo_apply""".split())
# Even a read-only preview may launch C#. Only these operations are used here.
ALLOWED=set("""demo_doctor demo_status demo_history demo_revision demo_overview demo_scenarios
demo_diff demo_lint demo_screen demo_trace demo_check_screen""".split())
LABEL={'ok':'ОК','warning':'ВНИМАНИЕ','failed':'НЕ ПРОЙДЕНО','skipped':'ПРОПУСК','error':'ОШИБКА'}


class Failure(ValueError):
    pass


def check(ok,message='Данные разных запросов не совпали.'):
    if not ok:raise Failure(message)


def verify_tools(tools):
    names={t.name:t for t in tools}
    check(len(names)==len(tools) and set(names)==READ|OTHER,'Список инструментов не соответствует версии комплекта.')
    for name,t in names.items():
        a=t.annotations
        if name in READ:
            check(a and a.read_only_hint and a.destructive_hint is False and a.open_world_hint is False,
                  'Изменились признаки локального чтения у '+name)
        else:
            check(not a or not a.read_only_hint,'Неожиданный признак чтения у '+name)
    check(ALLOWED<=READ and not ALLOWED & OTHER,'Недопустимый список операций проверки.')
    check(names['demo_rollback'].input_schema['properties']['dry_run']['default'] is True,
          'Для отката по умолчанию требуется предпросмотр.')


def edge_key(edge):
    def pin(p):
        return p['id'],tuple(p['path']),p.get('property'),p.get('pin_id')
    return edge['kind'],edge['id'],pin(edge['source']),pin(edge['target'])


def inventory(meta,items,edges):
    nodes={r['id']:r for r in items}
    check(len(nodes)==len(items)==meta['total_items'] and len(edges)==meta['total_connections'])
    check(Counter(r['kind'] for r in items)==meta['counts'],'Не совпали количества узлов по видам.')
    check(Counter(r['kind'] for r in edges)==meta['links'],'Не совпали количества связей по видам.')
    pairs={'binding':('parameter','element'),'command':('element','parameter'),'read_value':('parameter','parameter')}
    unique=set()
    for e in edges:
        k=edge_key(e)
        check(k not in unique,'Дублирующаяся запись связи.')
        unique.add(k)
        src,dst=e['source'],e['target']
        a,b=nodes.get(src['id']),nodes.get(dst['id'])
        check(a and b and a['path']==src['path'] and b['path']==dst['path'],'Путь конца связи не совпал с деревом.')
        check((a['kind'],b['kind'])==pairs.get(e['kind']),'Неверное направление связи.')
    return nodes


def verify_screen(screen,elements,info,rows):
    check(info['screen']==screen and info['connected_only'] is False)
    check([r['element'] for r in rows]==sorted(elements,key=lambda e:(e['z'],e['id'])),
          'Геометрия или порядок элементов окна не совпадают с инвентаризацией.')
    edges=[]
    counts=dict(elements=len(rows),connected=0,bindings=0,commands=0)
    for n,row in enumerate(rows,1):
        check(row['number']==n)
        item=row['element']
        counts['connected']+=int(bool(row['bindings'] or row['commands']))
        for kind,side in [('binding','target'),('command','source')]:
            for edge in row[kind+'s']:
                check(edge['kind']==kind and edge[side]['id']==item['id'],'Связь относится к другому элементу.')
                check(edge[side].get('pin_id') and edge[side].get('property'),'Нет свойства или вывода элемента.')
                counts[kind+'s']+=1
                edges.append(edge_key(edge))
    check(counts==info['summary'],'Не совпали счётчики связей и элементов окна.')
    return edges


class Smoke:
    def __init__(self,revision=None,expected=None,deep=False,required='auto',strict=False):
        self.revision=revision
        self.expected=expected
        self.deep=deep
        self.required=required
        self.strict=strict
        self.rows=[]
        self.calls=Counter()
        self.meta=dict(schema_version=1,deep=deep,required=required,strict=strict)
        self.step='STDIO'

    def add(self,code,message,status='ok',**details):
        self.rows.append(dict(code=code,status=status,message=message,details=details))

    def result(self):
        counts=Counter(row['status'] for row in self.rows)
        state=next((s for s in ('error','failed','warning') if counts[s]),'ok')
        code=3 if state=='error' else 2 if state=='failed' or (state=='warning' and self.strict) else 0
        return dict(**self.meta,status=state,exit_code=code,counts={s:counts[s] for s in LABEL},
                    calls=dict(sorted(self.calls.items())),checks=self.rows)

    async def call(self,tool,**args):
        check(tool in ALLOWED,'Операция отсутствует в списке разрешённых проверок.')
        self.calls[tool]+=1
        return await self.request(tool,**args)

    async def history(self,head,total):
        rows=[]
        while True:
            data=await self.call('demo_history',limit=100,offset=len(rows),expected_revision=head)
            check(data['current']==head and data['total']==total and len(data['items'])<=100)
            rows.extend(data['items'])
            if not data['has_more']:
                check(data['next_offset'] is None)
                break
            check(data['items'] and data['next_offset']==len(rows)<total)
        by_id={r['revision']:r for r in rows}
        check(len(by_id)==len(rows)==total and rows[0]['revision']==head and rows[-1]['revision']=='baseline')
        for a,b in zip(rows,rows[1:]):
            check(a['parent']==b['revision'] and a['parent_sha256']==b['sha256'],'Разрыв в истории ревизий.')
            if a['action']=='rollback':
                check(a['restored_from']==b['parent'] and a['sha256']==b['parent_sha256'],'Не совпал источник отката.')
        return by_id

    def pinned(self,page):
        check(page['current']==self.head and all(page[k]==v for k,v in self.header.items()),
              'Ревизия или хеш изменились между запросами.')

    async def pages(self,tool,**args):
        rows=[]
        first=None
        while True:
            data=await self.call(tool,**self.pin,**args,limit=60,offset=len(rows))
            self.pinned(data)
            check(data['offset']==len(rows) and len(data['results'])<=60,'Ошибка смещения страницы.')
            info={k:v for k,v in data.items() if k not in ('offset','results','next_offset')}
            if first is None:
                first=info
                if tool!='demo_revision':args['report_id']=data['report_id']
                else:check(info['section']==args['section'])
            check(first==info,'Поменялись параметры отчёта.')
            rows.extend(data['results'])
            if data['next_offset'] is None:break
            check(data['results'] and data['next_offset']==len(rows)<data['total'],'Ошибка перехода к следующей странице.')
        check(len(rows)==first['total'],'Неполный набор строк.')
        return first,rows

    async def verify(self,session,request,version):
        self.request=request
        self.step='TOOLS'
        tools=(await session.list_tools()).tools
        verify_tools(tools)
        self.add('TOOLS','Сеанс stdio и перечень инструментов проверены.',tools=len(tools),read_only=len(READ))
        self.step='DOCTOR'
        doctor=await self.call('demo_doctor',deep=self.deep)
        self.meta['server_version']=doctor['server_version']
        check(doctor['server_version']==version and doctor['deep']==self.deep,'Сверьте версию сервера и клиента.')
        problems=[r['code'] for r in doctor['checks'] if r['status'] in ('warning','error')]
        if doctor['status']=='error' or not doctor.get('snapshot'):
            self.add('DOCTOR','Проверьте установку с помощью doctor.py. Чтение проекта пропущено.','error',issues=problems)
            return
        snapshot=doctor['snapshot']
        check(snapshot['verified_snapshots']==(snapshot['revisions'] if self.deep else 1))
        self.add('DOCTOR','Проверены комплект и целостность снимков.',doctor['status'],
                 revisions=snapshot['revisions'],verified=snapshot['verified_snapshots'],issues=problems)
        self.step='HISTORY'
        start=await self.call('demo_status')
        self.head=start['revision']
        self.meta['current']=self.head
        check(self.expected is None or self.head==self.expected,'Активная ревизия отличается от ожидаемой.')
        check(start['sha256']==snapshot['sha256'] and self.head==snapshot['revision'] and start['server_version']==version)
        records=await self.history(self.head,snapshot['revisions'])
        check(records[self.head]['sha256']==start['sha256'] and records[self.head]['version']==start['version'])
        rev=self.head if self.revision is None else self.revision
        check(rev in records,'Запрошенная ревизия отсутствует в подтверждённой истории.')
        self.pin=dict(revision=rev,expected_revision=self.head)
        self.header=dict(project='demo',revision=rev,version=records[rev]['version'],sha256=records[rev]['sha256'])
        self.meta.update(self.header)
        self.add('HISTORY','Цепочка ревизий и выбранный снимок согласованы.',historical=rev!=self.head)
        self.step='INVENTORY'
        meta=await self.call('demo_revision',section='overview',**self.pin)
        self.pinned(meta)
        if rev==self.head:
            active=await self.call('demo_overview',expected_revision=self.head)
            check(active=={k:v for k,v in meta.items() if k not in ('section','current')})
        _,items=await self.pages('demo_revision',section='items')
        _,edges=await self.pages('demo_revision',section='connections')
        inventory(meta,items,edges)
        self.add('INVENTORY','Проверены состав, страницы и направления связей.',items=len(items),connections=len(edges))
        self.step='DIFF'
        diff=await self.call('demo_diff',before=rev,after=rev,expected_revision=self.head)
        check(diff['current']==self.head and diff['before']==diff['after']==self.header)
        check(diff['total']==diff['summary']['total']==0 and diff['results']==[] and diff['next_offset'] is None
              and diff['summary']['content_id']==hashlib.sha256(b'[]').hexdigest(),'Сравнение снимка с собой выявило различия.')
        self.add('DIFF','Сравнение снимка с собой вернуло ноль изменений.')
        self.step='SCREENS'
        screens=[r for r in items if r['kind']=='screen']
        mapped=[]
        for window in screens:
            elements=[r for r in items if r['kind']=='element' and r['parent_id']==window['id']]
            info,rows=await self.pages('demo_screen',item_id=window['id'])
            mapped.extend(verify_screen(window,elements,info,rows))
        check(Counter(mapped)==Counter(edge_key(e) for e in edges if e['kind']!='read_value'),
              'Связи окон расходятся с общей выгрузкой.')
        screen_ids={r['id'] for r in screens}
        check(all(r['parent_id'] in screen_ids for r in items if r['kind']=='element'),'Элемент без окна.')
        if screens:self.add('SCREENS','Порядок слоёв, размеры и связи окон совпадают с выгрузкой.',
                            screens=len(screens),elements=meta['counts'].get('element',0),flows=len(mapped))
        else:self.add('SCREENS','В выбранном снимке нет окон.','skipped')
        self.step='TRACE'
        sampled=[]
        for kind in ('binding','command','read_value'):
            sample=next((e for e in edges if e['kind']==kind),None)
            if not sample:continue
            root=sample['source']['id']
            info,rows=await self.pages('demo_trace',item_id=root,direction='outgoing',max_depth=1)
            check(info['root']['id']==root and Counter(edge_key(e) for e in rows)==
                  Counter(edge_key(e) for e in edges if e['source']['id']==root),'Трассировка не совпадает с выгрузкой.')
            for row in rows:
                check(row['reached_via']==[dict(direction='outgoing',depth=1,route_ids=[root,row['target']['id']])],
                      'Неверное направление трассы.')
            sampled.append(kind)
        if sampled:self.add('TRACE','Сверена одна исходящая трасса каждого имеющегося вида.',kinds=sampled)
        else:self.add('TRACE','Нет связей для трассировки.','skipped')
        self.step='LINT'
        lint,issues=await self.pages('demo_lint')
        summary=lint['summary']
        verify=summary['checked']
        check(verify['screens']==len(screens) and verify['elements']==meta['counts'].get('element',0))
        check(verify['commands']==meta['links'].get('command',0) and verify['bindings']==meta['links'].get('binding',0))
        check(summary['total']==len(issues)==summary['warnings']+summary['errors'])
        check(summary['errors']==sum(i['severity']=='error' for i in issues)
              and summary['warnings']==sum(i['severity']=='warning' for i in issues))
        check(dict(Counter(i['code'] for i in issues))==summary['by_code'])
        severity='failed' if summary['errors'] else 'warning' if summary['warnings'] else 'ok'
        self.add('LINT','Диагностика графики и связей завершена.',severity,
                 errors=summary['errors'],warnings=summary['warnings'],by_code=summary['by_code'],
                 sample=[dict(code=i['code'],path=i['path']) for i in issues[:5]])
        self.step='DESIGN'
        catalog=await self.call('demo_scenarios')
        check(catalog['server_version']==version and [m['scenario'] for m in catalog['scenarios']]==['station','reserve'])
        for spec in catalog['scenarios']:
            name=spec['scenario']
            code=name.upper()
            present=any(w['path']==spec['screen'] for w in screens)
            if not present and self.required not in (name,'both'):
                self.add(code,'Окно сценария отсутствует и не запрошено.','skipped')
                continue
            report=await self.call('demo_check_screen',scenario=name,limit=5,**self.pin)
            self.pinned(report)
            summary=report['summary']
            check(report['scenario']==name and report['scenario_sha256']==spec['scenario_sha256']
                  and report['screen']==spec['screen'] and report['total']==summary['differences'])
            check(summary['matches'] is (report['total']==0) and summary['checked']>=1)
            check(report['offset']==0 and len(report['results'])==min(5,report['total'])
                  and all(r['status']!='match' for r in report['results']))
            check(present or not summary['matches'],'Пропущенное окно ошибочно отмечено как проверенное.')
            self.add(code,'Сверка с описанием окна и оборудования.','ok' if summary['matches'] else 'failed',
                     checked=summary['checked'],differences=report['total'],present=present,
                     sample=[dict(path=r['path'],status=r['status'],fields=r['fields']) for r in report['results']])
        self.step='STABILITY'
        check(records==await self.history(self.head,len(records)) and start==await self.call('demo_status'),
              'Состояние лаборатории изменилось. Повторите проверку.')
        self.add('STABILITY','Текущая ревизия, её хеш и история совпали в начале и в конце.')


async def run(revision=None,expected=None,deep=False,required='auto',strict=False):
    test=Smoke(revision,expected,deep,required,strict)
    try:
        from client import connect
        sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
        from demo_package import VERSION
        async with asyncio.timeout(420):
            async with connect() as (session,call):
                await test.verify(session,call,VERSION)
    except Exception as exc:
        while isinstance(exc,BaseExceptionGroup):exc=exc.exceptions[0]
        message=str(exc) if isinstance(exc,Failure) else 'Проверка прервана. Проверьте комплект и повторите запуск.'
        test.add(test.step,message,'error',reason=type(exc).__name__)
    return test.result()


def render(report):
    lines=['MasterSCADA MCP '+report.get('server_version','')+' · '+LABEL[report['status']]]
    if 'revision' in report:
        lines.extend(['Проект '+report['version']+' · ревизия '+report['revision'],'SHA-256 '+report['sha256']])
    labels={'tools':'Инструментов','read_only':'Только чтение','revisions':'Снимков','verified':'Проверено хешей',
            'items':'Позиций','connections':'Связей','screens':'Окон','elements':'Элементов','flows':'Связей окон',
            'checked':'Проверок','differences':'Расхождений','errors':'Ошибок','warnings':'Предупреждений',
            'issues':'Коды диагностики','reason':'Причина','kinds':'Виды связей'}
    for row in report['checks']:
        details=row['details']
        lines.append(f"[{LABEL[row['status']]}] {row['code']} · {row['message']}")
        parts=[]
        for k,v in details.items():
            if k=='historical' and v:parts.append('Использован сохранённый снимок')
            if k=='present' and not v:parts.append('Требуемое окно отсутствует')
            if k in labels and v!=[]:
                if isinstance(v,list):v=', '.join(v)
                parts.append(f"{labels[k]} {v}")
        if parts:lines.append('  '+' · '.join(parts))
        for hit in details.get('sample',()):
            path=' / '.join(hit.get('path') or [])
            lines.append('  '+str(hit.get('code') or hit.get('status'))+' · '+path)
    lines.append('Адаптер C#, редактор и Runtime не запускались. Код завершения '+str(report['exit_code'])+'.')
    return '\n'.join(lines)


class Parser(argparse.ArgumentParser):
    def error(self,message):
        self.print_usage(sys.stderr)
        self.exit(3,f'{self.prog}: {message}\n')


def main():
    parser=Parser(description='Offline MCP smoke test. Reads the prepared Examples lab only.')
    parser.add_argument('--revision')
    parser.add_argument('--expected-revision')
    parser.add_argument('--require',choices=['auto','station','reserve','both'],default='auto')
    parser.add_argument('--strict',action='store_true',help='Also fail on warnings')
    parser.add_argument('--deep',action='store_true')
    parser.add_argument('--json',action='store_true')
    args=parser.parse_args()
    result=asyncio.run(run(args.revision,args.expected_revision,args.deep,args.require,args.strict))
    if not sys.stdout.isatty():sys.stdout.reconfigure(encoding='utf8')
    print(json.dumps(result,ensure_ascii=False,indent=2) if args.json else render(result))
    return result['exit_code']


if __name__=='__main__':raise SystemExit(main())
