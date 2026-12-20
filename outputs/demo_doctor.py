"""Offline package and lab preflight. Importable without MCP or any third-party modules."""
from collections import Counter
from contextlib import contextmanager
from hashlib import sha256
from importlib import metadata
from pathlib import Path
import os,shutil,stat,struct,sys

if __package__:
    from .demo_package import VERSION,PACKAGES,SPECS,FIREBIRD_SHA256
else:
    from demo_package import VERSION,PACKAGES,SPECS,FIREBIRD_SHA256

ROOT=Path(__file__).resolve().parents[1]
MODULES=('workflow_guide','logic_table','logic_trace','archive_receipt','archive_duty','native_vectors','archive_trends','event_history','modbus_map','runtime_online','pen_preview','native_design','native_workspace','native_inspect','existing_reports','matrix','report_clock','periods','demo_reports','equipment','logic_assets','logic_enum','logic_existing','logic_timer','logic_bits','logic_model','logic_ops','logic_runtime','native_advanced','native_signals','native_topology','native_replay','native_batch','native_program','masterscada_mcp','demo_diagram','diagram_svg','demo_st','demo_simulation','demo_bench','demo_bench_worker','demo_store','demo_scenarios','demo_package','demo_doctor',
         'demo_inventory','demo_lint','demo_diff','demo_graph','demo_check','demo_validate')
HELPERS=('host/Analog.cs','host/ReportWires.cs','host/DisplaySwap.cs','host/AlarmInput.cs','host/SignalArchive.cs','host/PenSize.cs','host/Pens.cs','host/Design.cs','host/DesignBench.cs','host/ExistingReports.cs','host/FilterProof.cs','host/Matrix.cs','report_worker.py','host/Periods.cs','host/PeriodExport.cs','host/Reports.cs','host/Assets.cs','host/Library.cs','host/Advanced.cs','host/Topology.cs','native_stage.py','host/Native.cs','client.py','host/Graph.cs','fbd_example.json','fbd_timers.json','fbd_counters.json','lad_blocks.json','patch_count.json','patch_lad.json','patch_pulse.json','lad_example.json','fbd_edit.json','lad_edit.json','diagram.py','host/Structured.cs','st_channels.json','st_example.json','st_demo.py','host/Simulation.cs','setup.ps1','host/Program.cs','host/Probe.csproj','doctor.py','screen_demo.py','check_screen.py','validate_steps.py','validation-errors.json','smoke.py','export_demo.py','find_demo.py')
COMPONENTS=('MasterSCADA.Report.dll','Stimulsoft.Report.dll','Stimulsoft.Base.dll','InSAT.Framework.Core.dll','MasterSCADA.View.dll','MasterSCADA.Controllers.dll',
            'ms4d.deps.json','Probe.deps.json','Probe.runtimeconfig.json')
MIN_FREE=2*1024**3


def regular(base,relative,directory=False):
    """Check every relative component without following reparse points."""
    path=base/relative
    try:
        for node in [*reversed(path.parents),path]:
            if node==base or not node.is_relative_to(base):continue
            attrs=node.lstat()
            if stat.S_ISLNK(attrs.st_mode) or getattr(attrs,'st_file_attributes',0)&0x400:return False
            if node!=path and not stat.S_ISDIR(attrs.st_mode):return False
        if directory:return stat.S_ISDIR(attrs.st_mode)
        return stat.S_ISREG(attrs.st_mode) and attrs.st_nlink==1 and attrs.st_size>0
    except OSError:return False


def readable_source(root,rel):
    if not regular(root,rel):return False
    try:
        file=root/rel
        if file.stat().st_size>1024*1024:return False
        if file.suffix=='.py':compile(file.read_bytes(),str(rel),'exec')
        return True
    except (OSError,SyntaxError,ValueError,OverflowError):return False


def matches(root,rel,digest,limit):
    if not regular(root,rel):return False
    try:
        file=root/rel
        return file.stat().st_size<=limit and sha256(file.read_bytes()).hexdigest()==digest
    except OSError:return False


def pe64(root,rel):
    if not regular(root,rel):return False
    try:
        with (root/rel).open('rb') as f:
            block=f.read(4096)
            pos=int.from_bytes(block[60:64],'little')
            return block[:2]==b'MZ' and pos>=64 and block[pos:pos+6]==b'PE\0\0d\x86'
    except OSError:return False


def dependency_versions():
    values={}
    for name in PACKAGES:
        try:values[name]=metadata.version(name)
        except (metadata.PackageNotFoundError,OSError,ValueError,KeyError):values[name]=None
    return values


class Busy(Exception):
    pass


@contextmanager
def inspection_lock(store):
    """Acquire the existing lock read-only. Never create a lock file or open Firebird."""
    import msvcrt
    if not store.lock.acquire(blocking=False):raise Busy
    try:
        path=store.lab/'editor.lock'
        if not os.path.lexists(path):
            # Fresh labs have no lock yet. Validate that no first writer appeared.
            yield
            if os.path.lexists(path):raise Busy
            return
        with store.local(path).open('rb') as fp:
            try:msvcrt.locking(fp.fileno(),msvcrt.LK_NBRLCK,1)
            except OSError as exc:raise Busy from exc
            try:yield
            finally:
                fp.seek(0)
                msvcrt.locking(fp.fileno(),msvcrt.LK_UNLCK,1)
    finally:store.lock.release()


def verify_snapshots(store,deep):
    with inspection_lock(store):
        head,rows=store.timeline()
        selected=rows if deep else (head,)
        for rev in selected:
            _,rec=store.checked(rev)
            if rec!=rows[rev]:raise Busy
        if store.pointer()!=head:raise Busy
        return dict(revision=head,project_version=rows[head]['version'],sha256=rows[head]['sha256'],
                    revisions=len(rows),verified_snapshots=len(selected),revision_limit=store.MAX_REVISIONS,
                    remaining_revisions=store.MAX_REVISIONS-len(rows))


def summarize(checks):
    counts=Counter(row['status'] for row in checks)
    return dict(status='error' if counts['error'] else 'warning' if counts['warning'] else 'ok',
                counts={k:counts[k] for k in ('ok','warning','error','skipped')})


def inspect_package(store=None,deep=False,*,root=ROOT):
    """No caller-supplied directory is exposed through MCP or the command line."""
    checks=[]
    def add(code,status,message,**details):
        checks.append(dict(code=code,status=status,message=message,details=details))
    def check(key,ok,good,bad,**details):
        add(key,'ok' if ok else 'error',good if ok else bad,**details)
    valid_python=sys.platform=='win32' and struct.calcsize('P')==8 and sys.version_info>=(3,11)
    check('PYTHON',valid_python,'Доступен Python x64 для Windows.','Используйте Windows и Python x64 от 3.11. Проверенная версия — 3.14.',
          version=sys.version.split()[0],bits=struct.calcsize('P')*8,platform=sys.platform)
    versions=dependency_versions()
    missing=[k for k,v in versions.items() if not v]
    different=[k for k,v in PACKAGES.items() if v and versions[k] and versions[k]!=v]
    add('DEPENDENCIES','error' if missing else 'warning' if different else 'ok',
        'Установите зависимости из requirements.txt в выбранное окружение.' if missing else
        'Версии отличаются от проверенной сборки. Сверьте requirements.txt.' if different else
        'Найдены пакеты Python проверенных версий. Для pydantic проверено наличие.',
        versions=versions,missing=missing,different=different)
    sources=['outputs/'+name+'.py' for name in MODULES]+['work/dev8/'+name for name in HELPERS]
    bad=[name for name in sources if not readable_source(root,name)]
    check('PACKAGE_FILES',not bad,'Исходники сервера и основные файлы установки на месте.',
          'Проверьте состав исходного дерева. Проверьте повреждённые и отсутствующие файлы.',invalid=bad)
    bad=[name for name,(file,digest,_) in SPECS.items() if not matches(root,'work/dev8/'+file,digest,131072)]
    check('SCENARIOS',not bad,'Хеши обоих встроенных сценариев совпадают.',
          'Восстановите исходные JSON сценариев из репозитория этой версии.',invalid=bad)
    try:
        free=shutil.disk_usage(root).free
        check('FREE_SPACE',free>=MIN_FREE,'Для подготовки временной копии есть минимум 2 ГиБ.',
              'Освободите место для работы с копией. Нужно минимум 2 ГиБ.',free_mib=free//2**20,minimum_mib=2048)
    except OSError:add('FREE_SPACE','warning','Не удалось проверить свободное место.')
    rel=Path('work/dev8/lab')
    lab=root/rel
    lab_ok=regular(root,rel,True)
    check('LAB',lab_ok,'Локальная папка lab найдена.',
          'Подготовьте лабораторию через work/dev8/setup.ps1 в новой папке. При наличии ссылки используйте обычную папку.')
    snapshot=None
    if lab_ok:
        binary=rel/'bin'
        probe=binary/'Probe.dll'
        check('PROBE',pe64(root,probe),'В Probe.dll найден заголовок PE x64.',
              'Проверьте сборку адаптера Probe.dll и локальный build.log.')
        fb=binary/'fb_x64'/'fbembed.dll'
        check('FIREBIRD',matches(root,fb,FIREBIRD_SHA256,16*1024*1024),
              'SHA-256 локального fbembed.dll совпадает с проверенной сборкой.',
              'Сверьте локальную библиотеку Firebird с комплектом MasterSCADA 1.3.10.34027.')
        absent=[name for name in COMPONENTS if not regular(root,binary/name)]
        check('COMPONENTS',not absent,'Найдены основные компоненты адаптера и компилятора.',
              'Подготовьте изолированную копию компонентов через setup.ps1.',missing=absent)
        valid_layout=(regular(root,rel/'jobs',True) and regular(root,rel/'baseline',True)
                      and regular(root,rel/'current.txt') and regular(root,rel/'baseline.sha256'))
        check('LAYOUT',valid_layout,'Служебные папки и указатель ревизии найдены.',
              'Лаборатория подготовлена не полностью. Не меняйте current.txt вручную.')
        if not valid_layout or store is None or store.lab!=lab:
            add('HISTORY','skipped','Для проверки истории нужны модули сервера и подготовленная lab.')
        else:
            try:
                snapshot=verify_snapshots(store,deep)
            except Busy:
                add('LAB_BUSY','error','Идёт другая операция с демопроектом. Повторите проверку после её окончания.')
            except Exception as exc:
                # Do not expose paths, arbitrary database content or raw tracebacks in MCP reports.
                add('HISTORY','error','Не удалось подтвердить целостность истории или снимка. Сохраните копии и проверьте локальные файлы.',reason=type(exc).__name__)
            else:
                if snapshot['remaining_revisions']==0:
                    add('HISTORY','warning','Достигнут предел истории. Новые ревизии и откат недоступны. Сохраните лабораторию и подготовьте отдельную копию.',**snapshot)
                else:add('HISTORY','ok','Проверены цепочка и хеши всех снимков.' if deep else
                    'Проверены цепочка метаданных и хеш текущего снимка.',**snapshot)
    else:
        for name in ('PROBE','FIREBIRD','COMPONENTS','LAYOUT','HISTORY'):
            add(name,'skipped','Требуется локальная лаборатория.')
    add('EXECUTION','skipped','Среда .NET, запуск Probe, компилятор, редактор и Runtime не проверялись.')
    return dict(schema_version=1,server_version=VERSION,deep=deep,snapshot=snapshot,checks=checks,
                **summarize(checks))
