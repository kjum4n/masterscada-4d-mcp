"""Offline checks for the subset of MasterSCADA HMI supported by this adapter."""
from collections import Counter,defaultdict
from mcp.server.mcpserver.exceptions import ToolError

MOMENTARY='Кнопка'
TOGGLE='Кнопка с фиксацией'
BUTTONS={MOMENTARY,TOGGLE}
CHECKED='Designer.Layout.IsChecked'
VISIBLE='Designer.Layer.IsVisible'
TEXT='Designer.Font.Text'
COMMANDS={'Насос':{'Пуск','Стоп','РМУ'},
          'Задвижка':{'УпрОткрыть','УпрЗакрыть','УпрОстановить','РМУ'}}
TEXT_TYPES={'BOOL','INT','DINT','REAL','STRING','Mode','BaseObjects.Mode'}


def analyze(data,screen_id=None):
    items={n['id']:n for n in data['items']}
    screens={i:r for i,r in items.items() if r['kind']=='screen'}
    elements={i:r for i,r in items.items() if r['kind']=='element'}
    if screen_id is not None and screen_id not in screens:
        raise ToolError('Unknown screen ID')
    raw=data.get('_hmi',{})
    owners=raw.get('owners',{})
    main_id=raw.get('main_id')
    issues=[]
    counts=Counter()

    def in_scope(sid):
        return screen_id is None or screen_id==sid

    def issue(code,node,message,*,level='error',sid=None,edge=None,**details):
        if sid is None and node:
            if node['kind']=='screen':sid=node['id']
            elif node['kind']=='element':sid=node['parent_id']
        if sid is not None and not in_scope(sid):return
        issues.append(dict(severity=level,code=code,screen_id=sid,
                           item_id=node['id'] if node else main_id,
                           path=node['path'] if node else [],connection_id=edge,
                           recommendation=message,details=details))

    referenced=raw.get('startup_targets')
    if referenced is None:
        first=data.get('summary',{}).get('startup_screen_id')
        referenced=[first] if first is not None else [i for i,r in screens.items() if r.get('startup')]
    if len(referenced)>1:
        issue('STARTUP_MULTIPLE',None,'Оставьте одну ссылку на стартовое окно.',targets=referenced)
    if not referenced and screens:
        issue('STARTUP_UNSET',None,'Проверьте, требуется ли назначить стартовое окно.',level='warning')
    for target in referenced:
        if target not in screens:
            issue('STARTUP_UNRESOLVED',None,'Проверьте ссылку на окно в дереве объектов.',target_id=target)
    configured={i for i,r in screens.items() if r.get('startup')}
    if configured!=set(referenced)&screens.keys() and all('startup' in r for r in screens.values()):
        issue('STARTUP_MISMATCH',None,'Сверьте стартовое окно с настройкой экрана АРМ.',targets=referenced)

    def valid_size(node):
        return all(type(node.get(k)) is int and node[k]>0 for k in ('width','height'))

    for sid,screen in screens.items():
        if not in_scope(sid):continue
        counts['screens']+=1
        if any(screen.get(k) is None for k in ('width','height')):
            issue('SCREEN_SIZE_UNKNOWN',screen,'Сверьте размеры окна в редакторе. Размеры выгружены не полностью.',level='warning')
        elif not valid_size(screen):
            issue('SCREEN_SIZE',screen,'Укажите положительные ширину и высоту окна.',
                  width=screen.get('width'),height=screen.get('height'))
    zorder=defaultdict(list)
    for i,node in elements.items():
        sid=node.get('parent_id')
        if not in_scope(sid):continue
        counts['elements']+=1
        if node.get('template') in BUTTONS:counts['buttons']+=1
        screen=screens.get(sid)
        if not screen:
            issue('ELEMENT_OWNER',node,'Проверьте принадлежность элемента окну.',owner_id=sid)
            continue
        if not node.get('template'):
            issue('TEMPLATE_UNRESOLVED',node,'Проверьте ссылку на шаблон элемента.',level='warning')
        if any(node.get(k) is None for k in ('width','height')):
            issue('ELEMENT_SIZE_UNKNOWN',node,'Проверьте размеры элемента в редакторе. Размеры выгружены не полностью.',level='warning')
        elif not valid_size(node):
            issue('ELEMENT_SIZE',node,'Укажите положительные размеры элемента.',
                  width=node.get('width'),height=node.get('height'))
        elif not all(type(node.get(k)) is int for k in ('x','y')):
            issue('POSITION_UNKNOWN',node,'Проверьте координаты элемента в редакторе.',level='warning')
        elif valid_size(screen):
            x,y,w,h=[node[k] for k in ('x','y','width','height')]
            if x<0 or y<0 or x+w>screen['width'] or y+h>screen['height']:
                issue('OUT_OF_BOUNDS',node,'Переместите элемент внутрь окна или измените его размеры.',
                      x=x,y=y,width=w,height=h,screen_width=screen['width'],screen_height=screen['height'])
        if type(node.get('z')) is int:zorder[(sid,node['z'])].append(node)
        else:issue('Z_UNKNOWN',node,'Проверьте порядок отображения элемента.',level='warning')
    for (sid,z),nodes in zorder.items():
        if len(nodes)>1:
            issue('DUPLICATE_Z',nodes[0],'Проверьте порядок наложения элементов с одинаковым Z.',
                  level='warning',z=z,element_ids=sorted(n['id'] for n in nodes))

    for invalid in raw.get('invalid',[]):
        sid=owners.get(invalid['id'])
        issue('CONNECTION_ARITY',screens.get(sid),'Сверьте вход и выход связи. Требуется по одному концу.',
              sid=sid,edge=invalid['id'],incoming=invalid['incoming'],outgoing=invalid['outgoing'])

    command_sources=defaultdict(list)
    commands=defaultdict(list)
    bindings=defaultdict(list)
    providers=set()
    for edge in data['connections']:
        kind=edge['kind']
        source,target=edge['source'],edge['target']
        if kind=='read_value':
            providers.add(target['id'])
            continue
        cid=edge['id']
        graphic,signal=(source,target) if kind=='command' else (target,source)
        item=elements.get(graphic['id'])
        sid=item.get('parent_id') if item else owners.get(cid)
        if in_scope(sid):counts['commands' if kind=='command' else 'bindings']+=1
        if item is None:
            issue('ELEMENT_UNRESOLVED',screens.get(sid),'Проверьте направление связи и ссылку на графический элемент.',
                  sid=sid,edge=cid,endpoint_id=graphic['id'])
            continue
        if cid in owners and owners[cid]!=sid:
            issue('CONNECTION_OWNER',item,'Проверьте, что связь и элемент принадлежат одному окну.',
                  edge=cid,owner_id=owners[cid])
        if kind=='command':command_sources[item['id']].append(cid)
        else:bindings[(item['id'],graphic.get('property'))].append(cid)
        attr=items.get(signal['id'])
        if not attr or attr['kind']!='parameter':
            issue('SIGNAL_UNRESOLVED',item,'Проверьте направление связи и ссылку на параметр.',
                  edge=cid,endpoint_id=signal['id'])
            continue
        dtype=attr.get('data_type')
        prop=graphic.get('property')
        template=item.get('template')
        def problem(code,text,level='error'):
            issue(code,item,text,level=level,edge=cid,signal_id=attr['id'],signal_path=attr['path'],
                  property=prop,data_type=dtype,template=template)
        if not dtype:problem('TYPE_UNKNOWN','Сверьте тип параметра с определением в библиотеке.','warning')
        if kind=='binding':
            if prop==VISIBLE:
                if dtype and dtype!='BOOL':problem('VISIBILITY_TYPE','Для видимости выберите сигнал BOOL.')
            elif prop==TEXT:
                if template and template!='Текст':problem('TEXT_TARGET','Направьте текст на элемент «Текст».')
                if dtype and dtype not in TEXT_TYPES:
                    problem('TEXT_TYPE','Выберите поддерживаемый тип текста или режима.')
                if dtype in ('Mode','BaseObjects.Mode') and attr['path'][-2:]!=['Состояния','Режим']:
                    problem('MODE_PATH','Сверьте путь к режиму оборудования с группой «Состояния».')
            elif prop is None:problem('PROPERTY_UNKNOWN','Уточните свойство входа элемента.','warning')
            else:problem('BINDING_PROPERTY','Сверьте свойство со списком поддерживаемых входов MCP.','warning')
        elif kind=='command':
            commands[attr['id']].append((item,cid))
            if prop!=CHECKED:problem('COMMAND_PROPERTY','Проверьте выход состояния нажатия кнопки.')
            if dtype and dtype!='BOOL':problem('COMMAND_TYPE','Выберите командный вход BOOL.')
            if template and template not in BUTTONS:
                problem('COMMAND_ELEMENT','Используйте кнопку для команды.')
            elif template and (template==TOGGLE)!=(attr['name']=='РМУ'):
                problem('BUTTON_KIND','Для РМУ нужна кнопка с фиксацией. Для остальных команд нужна обычная кнопка.')
            owner=items.get(attr.get('parent_id'))
            if not owner or owner['kind']!='instance':
                problem('COMMAND_INSTANCE','Выберите прямой командный вход экземпляра оборудования.')
            else:
                if sid in screens and owner.get('parent_id')!=screens[sid].get('parent_id'):
                    problem('COMMAND_SCOPE','Выберите оборудование объекта, которому принадлежит окно.')
                if not owner.get('template'):
                    problem('EQUIPMENT_UNKNOWN','Сверьте шаблон оборудования с библиотекой.','warning')
                elif attr['name'] not in COMMANDS.get(owner['template'],set()):
                    problem('COMMAND_TARGET','Проверьте команду по разрешённым входам насоса или задвижки.')

    for i,node in elements.items():
        sources=command_sources[i]
        if node.get('template') in BUTTONS and not sources:
            issue('BUTTON_UNBOUND',node,'Если кнопка готова к проверке, назначьте ей команду.',level='warning')
        if len(sources)>1:
            issue('BUTTON_MULTIPLE',node,'Оставьте одну команду на кнопке.',connection_ids=sorted(sources))
    for (i,prop),edges in bindings.items():
        if len(edges)>1:
            issue('INPUT_MULTIPLE',elements[i],'Оставьте один источник значения свойства.',
                  property=prop,connection_ids=sorted(edges))
    for i,pairs in commands.items():
        if len(pairs)>1 or i in providers:
            ids=sorted(c for _,c in pairs)
            for node,cid in pairs:
                issue('COMMAND_CONFLICT',node,'Проверьте другие кнопки и связи ReadValue на этом командном входе.',
                      edge=cid,signal_id=i,read_value=i in providers,connection_ids=ids[:25],command_count=len(ids))

    issues.sort(key=lambda r:(r['severity'],r['path'],r['code'],r['connection_id'] or 0,r['item_id'] or 0))
    errors=sum(r['severity']=='error' for r in issues)
    summary=dict(total=len(issues),errors=errors,warnings=len(issues)-errors,
                 checked={key:counts[key] for key in ('screens','elements','buttons','bindings','commands')},
                 by_code=dict(sorted(Counter(i['code'] for i in issues).items())))
    return dict(summary=summary,issues=issues)


def preview(report):
    return dict(summary=report['summary'],sample=report['issues'][:25],truncated=len(report['issues'])>25)


def enforce(report,policy):
    if policy=='off':return
    summary=report['summary']
    if summary['errors'] or (policy=='warnings' and summary['warnings']):
        raise ToolError('HMI check blocked the batch: '+report['issues'][0]['code']+'. Run demo_plan with include_lint=true.')

