"""Evaluate the generated ST self-test; no user-supplied endpoints, requests or writes."""
from pathlib import Path
import hashlib,json,subprocess,sys,shutil

# This snapshot cannot grant access or replace the live guards in demo_bench_worker.
def availability(osinfo):
    try:
        if any((p.info.get('name') or '').lower() in ('mplc.exe','nginx_imit.exe')
               for p in osinfo.process_iter(['name'])):
            return 'already_running',[]
        busy=sorted({c.laddr.port for c in osinfo.net_connections(kind='inet') if c.laddr and
                     c.laddr.port in (58141,58142,58143,8045) and c.status not in ('TIME_WAIT','FIN_WAIT2')})
        return ('occupied' if busy else 'clear'),busy
    except Exception:
        return 'unknown',[]

def preflight(store):
    import os
    from mcp.server.mcpserver.exceptions import ToolError
    enabled=os.getenv('MS4D_TRUSTED_TEST_HOST')=='1'
    status='not_requested'
    busy=[]
    checks=dict(opt_in=enabled)
    if enabled:
        try:
            import psutil
            status,busy=availability(psutil)
        except ImportError:
            status='psutil_missing'
        checks['service_slots']=status=='clear'
        def verified(f,digest):
            try:
                if not f.is_absolute() or f.drive.startswith('\\\\') or f.resolve()!=f or not f.is_file():return False
                with f.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()==digest
            except (OSError,ValueError,RuntimeError):return False
        exe=Path(os.getenv('ProgramFiles',''))/'MPSSoft/MasterSCADA 4D 1.3/bin/Config/MasterPLC/WIN64/mplc.exe'
        checks['runtime_binary']=verified(exe,'af68a29f56844f7feaa73a3ba531b265930421ab05f844cbc29c577557544378')
        base=store.lab/'bin/Config/MasterPLC/WIN64'
        web=base/'nginx/sbin/nginx_imit.exe'
        if not web.exists():web=base/web.name
        checks['imitation_binary']=verified(web,'4e2f05c849d130dc5ef5e8716cf1e9d9871599c401981c5bb61b25a6106f4f12')
        try:
            store.checked('baseline')
            checks['baseline']=True
        except (ToolError,OSError,ValueError,RuntimeError,store.ET.ParseError):
            checks['baseline']=False
    blocked=[key for key,v in checks.items() if not v]
    return dict(opt_in=enabled,checks=checks,blockers=blocked,service_state=status,busy_ports=busy,
                preflight_passed=not blocked,started=False,
                scope='Local snapshot only. No service requests, compilation or port reservation. Launch checks run again. Network isolation must be verified separately.')

def evaluate(rows,phases,options):
    pumps=['P'+str(i+1) for i in range(options['pumps'])]
    step=100//options['travel']
    delay=options['feedback']
    observed={r['ScanNo']:r for r in rows}
    events=[]
    modes=['Auto','Remote','Local','Offline']
    mode=1
    moving={'reset_while_moving','reset_healthy','remote_start','local_start','auto_run','restart','start_before_loss','move_before_loss'}
    for name,(a,b) in phases.items():
        if name in ('local','offline','auto','remote','offline_running','remote_return'):
            mode={'local':2,'offline':3,'auto':0,'remote':1,'offline_running':3,'remote_return':1}[name]
        group=[observed[t] for t in range(a,b+1) if t in observed]
        issues=[]
        def ensure(condition,msg):
            if not condition and msg not in issues:issues.append(msg)
        ensure(len(group)==b-a+1,'missing samples')
        if not group:
            events.append(dict(name=name,passed=False,errors=issues))
            continue
        for r in group:
            t=r['ScanNo']-a
            ensure(r['ModeNo']==mode and all(r['Is'+m] is (j==mode) for j,m in enumerate(modes)),'mode')
            ensure(r['Demand'] is (name in ('auto_run','reset_while_moving','reset_healthy')),'automatic demand')
            ensure(0<=r['VPos']<=100 and r['VClosed'] is (r['VPos']==0) and r['VOpen'] is (r['VPos']==100),'limit switches')
            ensure(not (r['VFwd'] and r['VRev']),'direction conflict')
            for k in pumps+['V']:
                fault=name in ('fault_inject','fault_trip','reset_inhibited','feedback_loss')
                alarm=name in ('reset_inhibited','clear_cause','repair_again') or (name in ('fault_trip','feedback_loss') and t>=(5 if k=='V' else delay+3))
                ensure(r[k+'Fault'] is fault,k+' fault')
                ensure(r[k+'Alarm'] is alarm,k+' alarm')
                if k!='V':
                    run=name in moving or (name in ('fault_trip','feedback_loss') and not alarm)
                    ensure(r[k+'Run'] is run,k+' latch')
                    ensure(r[k+'Fb'] is (run and not fault and (t+(4 if name=='reset_while_moving' else 0)>=delay or name in ('move_before_loss','reset_healthy'))),k+' feedback')
            prev=observed.get(r['ScanNo']-1)
            if prev:
                direction=1 if name in ('remote_start','local_start','auto_run','reset_while_moving','move_before_loss') else -1 if name in ('local_close','auto_stop') else 0
                pos=min(100,max(0,prev['VPos']+direction*step))
                ensure(r['VPos']==pos,'travel / hold')
                stall=name in ('fault_trip','feedback_loss') and t<5
                ensure(r['VFwd'] is ((direction==1 and pos<100) or stall),'open command')
                ensure(r['VRev'] is (direction==-1 and pos>0),'close command')
        last=group[-1]
        if name in ('reset_while_moving','reset_healthy','local_start'):ensure(last['VPos']==100,'opening')
        if name in ('auto_stop','local_close','remote_denied_local'):ensure(last['VPos']==0,'closing')
        if name=='remote_stop':ensure(0<last['VPos']<100,'partial stop')
        events.append(dict(name=name,passed=not issues,mode=modes[mode],scans=[a,b],valve=last['VPos'],
            running=sum(last[k+'Run'] for k in pumps),feedback=sum(last[k+'Fb'] for k in pumps),
            alarms=sum(last[k+'Alarm'] for k in pumps+['V']),errors=issues))
    return dict(passed=all(e['passed'] for e in events),checks=events,samples=len(observed),
                modes=sorted({e.get('mode','missing') for e in events}),checked_scans=sum(b-a+1 for a,b in phases.values()))

def run(store,folder,outputs,phases,options,*,judge=None,diagnostics=False):
    from mcp.server.mcpserver.exceptions import ToolError
    import importlib.util
    if not importlib.util.find_spec('psutil'):raise ToolError('Optional dependency psutil is missing')
    root=folder/'bench'
    root.mkdir()
    for name in ['sbin','conf','logs','temp']:(root/name).mkdir()
    shutil.copytree(folder/'cfg',root/'cfg')
    base=store.lab/'bin/Config/MasterPLC/WIN64'
    for name in ['nginx_imit.exe','libcrypto-3-x64.dll','libssl-3-x64.dll','zlib1.dll']:
        f=base/'nginx/sbin'/name
        if not f.exists():f=base/name
        shutil.copyfile(store.local(f),root/'sbin'/name)
    shutil.copyfile(store.local(base/'nginx/conf/fastcgi_params'),root/'conf/fastcgi_params')
    methods='GetState|Login|CreateDataSubscription|CreateMonitoredDataItems|PublishData'
    if diagnostics:
        if __package__:from . import runtime_online
        else:import runtime_online
        runtime_online.profile()
        methods='|'.join(sorted(runtime_online.METHODS))
    (root/'conf/local.conf').write_text("""pid logs/nginx.pid;
error_log logs/error.log;
events { worker_connections 32; }
http {
 access_log off;
 upstream fcgi_backend { server 127.0.0.1:58142; keepalive 4; }
 server {
  listen 127.0.0.1:8045;
  server_name 127.0.0.1;
  location ~ ^/Methods/(METHODS)$ {
   fastcgi_pass fcgi_backend;
   fastcgi_keep_conn on;
   fastcgi_param PATH_INFO /$1;
   include fastcgi_params;
  }
  location / { return 404; }
 }
}
""".replace('METHODS',methods),encoding='ascii')
    info=json.loads((root/'cfg/ProjInfo.json').read_bytes())
    cfg=dict(version=info['VersionEditsInfo']['ProjectVersion'],outputs=outputs,end=phases['finish'][1],
             record_packet=diagnostics,
             config_hash=hashlib.sha256((root/'cfg/config.bin').read_bytes()).hexdigest())
    (root/'bench.json').write_text(json.dumps(cfg),encoding='ascii')
    proc=subprocess.Popen([sys.executable,'-B',str(Path(__file__).with_name('demo_bench_worker.py').resolve())],
                          cwd=root,stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        out,err=proc.communicate(timeout=130)
    except (subprocess.TimeoutExpired,KeyboardInterrupt):
        (root/'stop').touch()
        proc.wait(timeout=20)
        raise ToolError('Runtime test interrupted')
    if proc.returncode or b'Stopped, loopback samples' not in out:
        reason=err.decode('utf8','replace').splitlines()
        raise ToolError('Isolated test failed: '+(reason[-1][:180] if reason else 'worker stopped'))
    rows=[json.loads(r) for r in (root/'trace.jsonl').read_bytes().splitlines()]
    report=judge(rows) if judge else evaluate(rows,phases,options)
    report.update(stopped=True,imitation=True,stimuli='internal ST on disposable fixture',tag_writes=0)
    return report
