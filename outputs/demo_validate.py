"""Static checks for the isolated Examples adapter. Only an in-memory symbol table changes."""
from collections import Counter,defaultdict
import json,struct
from pydantic import ValidationError
from mcp.server.mcpserver.exceptions import ToolError

COMMANDS={'Насос':{'Пуск','Стоп','РМУ'},
          'Задвижка':{'УпрОткрыть','УпрЗакрыть','УпрОстановить','РМУ'}}
TYPES={'text':{'BOOL','INT','DINT','REAL','STRING'},'mode':{'Mode','BaseObjects.Mode'},'visible':{'BOOL'}}
OPS={'object','group','instance','screen','parameter','link','bind','commands','startup','isolate_example'}


def bounded(steps):
    if not 1<=len(steps)<=64:raise ToolError('Use 1 to 64 steps')
    try:size=len(json.dumps(steps,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode())
    except (ValueError,TypeError,RecursionError):raise ToolError('Expected finite JSON step values')
    if size>524288:raise ToolError('Step batch exceeds 512 KiB')


def key(kind,path):
    # Windows and graphic elements have separate internal containers.
    return (kind if kind in ('screen','element') else 'node',tuple(p.casefold() for p in path))


def path_of(s):
    if s['op']=='link':return tuple(s['target'])
    if s['op']=='isolate_example':return ('Объект 1',)
    return tuple(s.get('parent',()))+(s['name'],)


def declarations(s):
    path=path_of(s)
    if s['op'] in ('object','group','instance','screen'):yield s['op'],path
    for tag in s.get('parameters',()):yield 'parameter',path+(tag['name'],)
    for g in s.get('elements',()):yield 'element',path+(g['name'],)


def same_value(kind,left,right):
    try:
        if kind=='REAL':
            return struct.pack('f',float(str(left).replace(',','.')))==struct.pack('f',float(right))
        if kind=='BOOL':
            return {'true':True,'false':False,'1':True,'0':False}[str(left).lower()]==(right=='True')
        return int(left)==int(right)
    except (ValueError,OverflowError,KeyError,TypeError):return False


class Validator:
    def __init__(self,g):
        self.rows=[]
        self.symbols={}
        self.ambiguous=set()
        self.future={}
        self.assignments={}
        self.providers={}
        self.start=None
        self.at=0
        self.op=None
        for node in g.items.values():
            path=tuple(node['path'])
            k=key(node['kind'],path)
            if k in self.symbols:self.ambiguous.add(k)
            self.symbols[k]=node
            if node['kind']=='screen' and node.get('startup'):self.start=path
        for edge in g.edges:
            src,dst=edge['source'],edge['target']
            a,b=tuple(src['path']),tuple(dst['path'])
            if edge['kind']=='read_value':self.providers[b]=a
            if edge['kind']=='binding':self.assignments[(b,dst.get('property'))]=(a,0)
            if edge['kind']=='command':
                self.assignments[(a,'command')]=(b,0)
                self.assignments[(b,'button')]=(a,0)

    def issue(self,code,path,message,severity='error',**details):
        self.rows.append(dict(step=self.at,op=self.op,path=list(path),code=code,severity=severity,
                              message=message,details=details))

    def lookup(self,path,kinds,optional=False):
        k=key(kinds[0],path)
        node=self.symbols.get(k)
        if k in self.ambiguous:
            self.issue('AMBIGUOUS',path,'В дереве найдено несколько совпадений. Уточните имена.')
        elif node is None:
            if not optional:
                future=self.future.get(k)
                if future and future>self.at:
                    self.issue('ORDER',path,'Сначала выполните шаг, который создаёт этот узел.',declared_at=future)
                else:self.issue('NOT_FOUND',path,'Узел отсутствует. Проверьте путь и предыдущие шаги.',expected=list(kinds))
            return None
        elif tuple(node['path'])!=path:
            self.issue('CASE',path,'Укажите имя с тем же регистром букв, что и в проекте.',stored=node['path'])
        elif node['kind'] not in kinds:
            self.issue('KIND',path,'Узел другого вида. Сверьте тип и путь.',expected=list(kinds),actual=node['kind'])
        else:return node
        return None

    def declare(self,path,kind,**fields):
        k=key(kind,path)
        if k not in self.symbols:
            self.symbols[k]=dict(kind=kind,path=path,proposed=True,**fields)
            return self.symbols[k]
        node=self.lookup(path,(kind,))
        if not node:return None
        diff=[]
        for name,value in fields.items():
            if name=='initial_value':
                if node.get(name) is None:
                    self.issue('INITIAL_UNKNOWN',path,'Начальное значение уточнит адаптер C#.','deferred')
                elif not same_value(fields['data_type'],node[name],value):diff.append(name)
            elif node.get(name)!=value:diff.append(name)
        if diff:self.issue('CONFLICT',path,'У существующего узла отличаются свойства. Сверьте их с проектом.',fields=diff)
        return node

    def signal(self,path,types):
        if key('parameter',path) not in self.symbols:
            for n in range(1,len(path)):
                item=self.symbols.get(key('instance',path[:n]))
                if item and item['kind']=='instance' and item.get('proposed'):
                    self.lookup(path[:n],('instance',))
                    self.issue('LIBRARY_SIGNAL',path,'Состав нового экземпляра и тип сигнала уточнит demo_plan.','deferred')
                    return None
            for n in range(len(path)-1,0,-1):
                future=self.future.get(key('instance',path[:n]))
                if future and future>self.at:
                    self.issue('ORDER',path,'Сначала создайте владельца сигнала.',declared_at=future)
                    return None
        node=self.lookup(path,('parameter',))
        if node and node.get('data_type') not in types:
            self.issue('SIGNAL_TYPE',path,'Тип сигнала не подходит для выбранного свойства.',expected=sorted(types),
                       actual=node.get('data_type'))
        return node

    def assign(self,path,prop,peer):
        prior=self.assignments.get((path,prop))
        if prior:
            other,step=prior
            if other!=peer:
                self.issue('ASSIGNED',path,'У свойства уже другая связь. Проверьте оба пути.',
                           property=prop,previous_step=step,previous=list(other),requested=list(peer))
            elif step and prop!='button':
                self.issue('REPEATED',path,'Та же связь уже задана в пакете.','warning',previous_step=step,property=prop)
        else:self.assignments[path,prop]=(peer,self.at)

    def connect(self,s):
        src,dst=tuple(s['source']),tuple(s['target'])
        a=self.lookup(src,('parameter',))
        b=self.lookup(dst,('parameter',))
        if not a or not b:return
        if not all(self.lookup(p[:-1],('object',)) for p in (src,dst)):return
        if a.get('data_type')!=b.get('data_type'):
            self.issue('LINK_TYPE',dst,'Для ReadValue выберите параметры одного типа.',source=list(src))
            return
        if dst in self.providers:
            if self.providers[dst]!=src:
                self.issue('PROVIDER',dst,'У параметра уже другой источник ReadValue.',previous=list(self.providers[dst]))
            return
        node=src
        seen=set()
        while node not in seen:
            if node==dst:
                self.issue('CYCLE',dst,'Связь замыкает цепь ReadValue. Измените источник.',source=list(src))
                return
            seen.add(node)
            if node not in self.providers:break
            node=self.providers[node]
        self.providers[dst]=src

    def hmi(self,s,path):
        if not self.lookup(path,('screen',)):return
        if self.op=='startup':
            if self.start and self.start!=path:
                self.issue('STARTUP_CONFLICT',path,'У АРМ уже назначено другое стартовое окно.',previous=list(self.start))
            else:self.start=path
        for binding in s.get('bindings',()):
            item=path+(binding['element'],)
            element=self.lookup(item,('element',))
            prop=binding['property']
            source=tuple(binding['source'])
            self.signal(source,TYPES[prop])
            if prop=='mode':
                if source[-2:]!=('Состояния','Режим') or len(source)<3:
                    self.issue('MODE_PATH',source,'Для режима нужен путь экземпляра с окончанием Состояния / Режим.')
                else:self.lookup(source[:-2],('instance',))
            if prop!='visible' and element and element.get('template')!='Текст':
                self.issue('LABEL',item,'Привязывайте текст и режим к элементу Текст.')
            if element:
                self.assign(item,'Designer.Layer.IsVisible' if prop=='visible' else 'Designer.Font.Text',source)
        for command in s.get('commands',()):
            item=path+(command['element'],)
            element=self.lookup(item,('element',))
            dest=tuple(command['target'])
            equipment=self.lookup(dest[:-1],('instance',))
            if dest[:-2]!=path[:-1]:
                self.issue('COMMAND_OWNER',dest,'Команда требует экземпляр у того же объекта, что и окно.')
            if equipment:
                if dest[-1] not in COMMANDS.get(equipment.get('template'),()):
                    self.issue('COMMAND_PORT',dest,'Эта команда не поддерживается для шаблона демонстрационного экземпляра.')
                else:self.signal(dest,{'BOOL'})
            expected='Кнопка с фиксацией' if dest[-1]=='РМУ' else 'Кнопка'
            if element and element.get('template')!=expected:
                self.issue('BUTTON',item,'Тип кнопки не соответствует команде.',expected=expected)
            if dest in self.providers:self.issue('COMMAND_PROVIDER',dest,'У входа уже есть источник ReadValue.')
            if element and equipment:
                self.assign(item,'command',dest)
                self.assign(dest,'button',item)

    def action(self,s):
        p=path_of(s)
        op=s['op']
        if op=='link':return self.connect(s)
        if op=='isolate_example':
            self.lookup(p,('object',))
            return
        if op in ('bind','commands','startup'):return self.hmi(s,p)
        if p[:-1] and not self.lookup(p[:-1],('object',) if op=='screen' else ('object','group')):return
        if op=='parameter':
            if not self.lookup(p,('object',)):return
        elif op=='screen':
            if not self.declare(p,op,width=s['width'],height=s['height'],background=s['background']):return
            for g in s['elements']:
                attrs={k:g[k] for k in ('x','y','width','height','fill')}
                if g['text']:attrs.update(text=g['text'],color=g['color'],font_size=g['font_size'])
                self.declare(p+(g['name'],),'element',template=g['kind'],**attrs)
            return
        elif op=='instance':
            node=self.declare(p,op,template=s['template'])
            if node and node.get('proposed'):
                self.issue('EXPANSION',p,'Проверка раскрытия библиотечного экземпляра выполняется в demo_plan.','deferred')
            return
        elif not self.declare(p,op):return
        for tag in s['parameters']:
            self.declare(p+(tag['name'],),'parameter',data_type=tag['type'],initial_value=tag['value'])

    def run(self,steps,parse):
        valid={}
        for self.at,raw in enumerate(steps,1):
            self.op=raw.get('op') if isinstance(raw.get('op'),str) and raw.get('op') in OPS else None
            try:s=parse(raw)
            except ValidationError as e:
                for error in e.errors(include_input=False,include_url=False,include_context=False)[:8]:
                    loc=[str(v)[:64] for v in error['loc'][:6]]
                    self.issue('SCHEMA',(),'Проверьте обязательные поля, типы и допустимые значения шага.',
                               field=loc,reason=error['type'])
                continue
            except ToolError as e:
                reason=str(e)[:160]
                if reason=='Self-link rejected':
                    self.issue('SELF_LINK',raw['source'],'Нельзя связать параметр с самим собой.')
                else:
                    hint='Проверьте состав и значения шага.'
                    if reason.startswith('BOOL requires'):hint='Значением BOOL должно быть true или false без кавычек.'
                    elif 'requires an integer' in reason:hint='Проверьте диапазон и целочисленный тип значения.'
                    elif reason.startswith('REAL '):hint='Значение REAL должно помещаться в диапазон float32.'
                    elif reason.startswith('Element outside'):hint='Элемент выходит за границы окна. Сверьте размеры и координаты.'
                    elif reason.startswith('Duplicate'):hint='Уберите повторяющиеся назначения или имена в шаге.'
                    elif reason.startswith('Use 1–64'):hint='Проверьте имя, допустимые символы и пробелы по краям.'
                    owner=raw.get('parent',[])+([raw['name']] if raw.get('name') else [])
                    path=owner if len(owner)<=33 and all(0<len(x)<=64 and x.isprintable() for x in owner) else []
                    self.issue('INVALID_STEP',path,hint,reason=reason)
                continue
            valid[self.at]=s
            for kind,p in declarations(s):self.future.setdefault(key(kind,p),self.at)
        for self.at,s in valid.items():
            self.op=s['op']
            self.action(s)
        self.rows.sort(key=lambda row:row['step'])
        counts=Counter(r['severity'] for r in self.rows)
        state='errors' if counts['error'] else 'incomplete' if counts['deferred'] else 'warnings' if counts['warning'] else 'clear'
        summary=dict(status=state,steps=len(steps),parsed=len(valid),errors=counts['error'],warnings=counts['warning'],
                     deferred=counts['deferred'],by_code=dict(sorted(Counter(r['code'] for r in self.rows).items())))
        return summary,self.rows
