"""Offline task index. Contains no dispatch, projects, network calls or service startup."""

# ID, title, extra search words, ordered tools, scope
GUIDES=(
    ('inspect','Поиск объектов и связей в проекте','поиск проект инвентаризация',
     'project_info find_objects object_links','Подготовьте отдельный архив в fixtures. Это чтение метаданных.'),
    ('logic','Проверка программы LAD или FBD','логика лестница сравнение',
     'native_programs native_read native_logic_vectors native_logic_trace','Выберите поддерживаемую булеву схему и задайте входы для трассировки.'),
    ('timing','Проверка таймеров и счётчиков на стенде','таймер триггер счетчик ton tof tp lad fbd',
     'bench_preflight native_programs native_read native_sequence_plan native_sequence_test',
     'Только изолированный стенд с явным разрешением. Сверьте кадры, окна переходов и plan_id. Тест запускает временный Runtime.'),
    ('patch','Правка и повторное чтение схемы LAD или FBD','блоки соединения редактирование',
     'native_programs native_read native_patch_plan native_patch_apply native_read',
     'Сверьте план до применения. Повторно откройте новую ревизию автономной копии.'),
    ('st','Проверка пользовательского блока ST','функциональный блок диагностика',
     'native_programs native_algorithm_read native_algorithm_diagnose','Выберите программу и связанные блоки в текущей ревизии.'),
    ('sources','Проверка источников библиотечных экземпляров','экземпляры библиотека насос привязки',
     'native_object_library native_instance_link_review native_template_archives native_instance_archive_map',
     'Задайте ожидаемые ID источников. Проверяйте каждый экземпляр отдельно от шаблона.'),
    ('instance_history','Архивы экземпляров в Runtime и закрытой копии','библиотека архивы экземпляров история',
     'native_instance_archive_map runtime_status runtime_archive_check archive_overview archive_instance_preflight archive_instance_verify',
     'Из карты перенесите разрешённые псевдонимы в локальный профиль стенда. Запросите include_receipt=true. После штатной остановки подготовьте закрытую копию и проверьте receipt по её хешу.'),
    ('pair','Сравнение двух архивных сигналов','архивы сравнение расхождения датчики',
     'archive_find archive_signal_review archive_pair_review','Выберите два ряда в одних единицах. Сохраните хеш и границы окна.'),
    ('trends','Полнота и диапазоны перьев тренда','тренды шкала график',
     'native_trend_pens native_trend_review native_pen_axis_preview','Передайте сведения о закрытом архиве и выберите перья. Предпросмотр не сохраняет шкалы.'),
    ('live','Связь с Runtime и свежесть сигналов','онлайн теги качество диагностика',
     'runtime_status runtime_read runtime_quality_review runtime_metrics','Только предварительно настроенный локальный стенд. Постоянное значение не доказывает устаревание.'),
    ('alarms','Активные аварии и повторные срабатывания','аварии журнал события runtime',
     'runtime_status runtime_active_alarms runtime_alarm_cycles runtime_alarm_repeats','Выберите период истории и проверьте полноту страниц. Без квитирования.'),
    ('events','Сверка порога аварии по журналу и архиву','аварии сообщения события причины',
     'archive_overview archive_event_journal archive_event_repeats archive_find archive_event_thresholds archive_event_context',
     'Выберите закрытые копии двух архивов. Укажите правило, ID сообщений и связанный ряд значений.'),
    ('screens','Проверка привязок мнемосхемы и отчёта','мнемосхемы экраны индикаторы отчеты',
     'native_design_catalog native_screen_bindings native_report_catalog native_screen_report_check',
     'Сверьте ожидаемые источники для элементов и параметров отчёта в одной ревизии.'),
    ('report','Изменение существующего отчёта','отчеты редактирование шаблоны',
     'native_report_catalog native_report_read native_report_edit_plan native_report_edit_apply native_report_read',
     'Сначала проверьте поддерживаемые изменения и план. После сохранения читайте новую ревизию.'),
    ('group','Одновременная работа группы за смену, сутки или месяц','отчеты насосы резерв excel pdf',
     'archive_find archive_group_duty archive_group_export','Выберите разные двоичные сигналы, задайте минимальное количество. Для экспорта повторите входы расчёта и report_id.'),
    ('flow','Расход по состоянию оборудования','отчеты объем интеграл расходомер excel pdf',
     'archive_find archive_flow_split archive_flow_export','Задайте метод интегрирования и единицу времени. Проверьте общие расходомеры перед экспортом.'),
    ('duty','Наработка и короткие пуски','отчеты простои насосы excel pdf',
     'archive_find archive_duty_report archive_duty_export','Укажите полярность входов и допустимые паузы. Пропуски не относятся к простою.'),
    ('modbus','Проверка адресов Modbus без опроса','каналы адреса регистры',
     'native_modbus_map modbus_table_review modbus_readdress_preview','Сверьте диапазоны и пересечения таблицы. Предпросмотр не меняет конфигурацию.'),
    ('restore','Возврат к предыдущей ревизии','откат восстановление',
     'native_history native_restore_plan native_restore_apply','Возврат затрагивает всю автономную ревизию. Проверьте текущую и целевую версии до применения.')
)

def guide(catalog,profiles,version,query='',read_only=False):
    def norm(s):return s.casefold().replace('ё','е')
    if len(query)>120 or (query and not query.isprintable()):raise ValueError('expected up to 120 printable characters')
    words=norm(query).split()
    by_name={t.name:t for t in catalog}
    matches=[]
    detail=None
    for key,title,keywords,tools,note in GUIDES:
        names=tools.split()
        if not set(names)<=by_name.keys():continue
        steps=[]
        common=set(profiles)
        for name in names:
            tool=by_name[name]
            ro=bool(tool.annotations and tool.annotations.read_only_hint)
            active=sorted(k for k,v in profiles.items() if name in v)
            common.intersection_update(active)
            steps.append(dict(tool=name,profiles=active,read_only=ro,required=tool.input_schema.get('required',[])))
        safe=all(s['read_only'] for s in steps)
        if read_only and not safe:continue
        exact=norm(query.strip())==key
        if not exact and not all(w in norm(' '.join((key,title,keywords,tools))) for w in words):continue
        entry=dict(id=key,title=title,read_only=safe,common_profiles=sorted(common))
        matches.append(entry)
        if exact:detail=dict(**entry,steps=steps,note=note)
    return dict(version=version,matches=matches if detail is None else [x for x in matches if x['id']==detail['id']],
                selected=detail,scope='Guidance only. Repeat with an exact id for steps. Profiles exclude full. No profile switching, configuration or actions performed.')
