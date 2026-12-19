from pathlib import Path
import urllib.request,json,time,sys
root=Path.cwd().resolve()
client=urllib.request.build_opener(urllib.request.ProxyHandler({}))
def call(method,**args):
    req=urllib.request.Request('http://127.0.0.1:8045/Methods/'+method,json.dumps(args).encode(),{'Content-Type':'application/json'})
    with client.open(req,timeout=4) as resp:
        result=json.load(resp)
    if result.get('code',0)!=0:raise RuntimeError(method,result.get('code'))
    return result
def observe(cfg,watch):
    state=call('GetState')
    if (state['projectId']!='1b337372-d37d-4a4d-bdc2-deac995d90cc' or str(state['projectVersion'])!=cfg['version'] or state.get('errorText')):
        raise RuntimeError('Unexpected project')
    session=call('Login',login='',password='',locale='ru')['sessionId']
    sub=call('CreateDataSubscription',sessionId=session)['subscriptionId']
    kw=dict(subscriptionId=sub,sessionId=session)
    items=[]
    keys=[]
    for i,name,typ in cfg['outputs']:
        items.append(dict(itemId=i,path='',taskId=0,type=typ,clientHandle=len(items)+1,dataSourceId='MPLCDataSource'))
        keys.append(name)
    res=call('CreateMonitoredDataItems',**kw,items=items)
    if len(items)!=len(res['items']) or any(i['statusCode']!=0 for i in res['items']):
        raise RuntimeError('Subscription failed')
    ack=0
    values={}
    start=time.monotonic()
    with (root/'trace.jsonl').open('x',encoding='utf8',buffering=1) as f:
        while True:
            watch()
            result=call('PublishData',**kw,ackSequenceNumber=ack)
            ack=result.get('sequenceNumber',ack)
            if result.get('recs'):
                for rec in result['recs']:
                    name=keys[rec['clientHandle']-1]
                    values[name]=rec.get('value')
                row={'t':round(time.monotonic()-start,3),**values}
                if cfg.get('record_packet'):
                    row['_packet']=[keys[r['clientHandle']-1] for r in result['recs']]
                print(json.dumps(row),file=f)
                if values.get('ScanNo',0)>=cfg['end']:return
            time.sleep(.015)

import psutil,subprocess,hashlib,os,ipaddress,socket
here=root
cfg=json.loads((root/'bench.json').read_bytes())
if os.environ.get('MS4D_TRUSTED_TEST_HOST')!='1' or root.name!='bench' or root.parent.parent.name!='build':
    raise RuntimeError('Requires a private compiled bench')
exe=Path(os.environ['ProgramFiles'])/'MPSSoft/MasterSCADA 4D 1.3/bin/Config/MasterPLC/WIN64/mplc.exe'
nginx=root/'sbin/nginx_imit.exe'
for file,sha in [(exe,'af68a29f56844f7feaa73a3ba531b265930421ab05f844cbc29c577557544378'),
                 (nginx,'4e2f05c849d130dc5ef5e8716cf1e9d9871599c401981c5bb61b25a6106f4f12')]:
    if file.resolve()!=file or hashlib.sha256(file.read_bytes()).hexdigest()!=sha:
        raise RuntimeError('Unverified Demo binary')
info=json.loads((root/'cfg/ProjInfo.json').read_bytes())
if not (info['ProjectName']=='Examples' and info['ProjectId']=='1b337372-d37d-4a4d-bdc2-deac995d90cc'
    and info['VersionEditsInfo']['ProjectVersion']==cfg['version'] and str(info['OptionsParametersInfo']['PLCConnectionsLimit'])=='0'
    and hashlib.sha256((root/'cfg/config.bin').read_bytes()).hexdigest()==cfg['config_hash']):
    raise RuntimeError('Invalid bench')
ports={58141,58142,58143,8045}
def require_free_bench():
    # Allow a short interval for Windows to release connections from a previous run.
    for attempt in range(11):
        if any(p.info['name'] and p.info['name'].lower() in ('mplc.exe','nginx_imit.exe')
               for p in psutil.process_iter(['name'])):
            raise RuntimeError('Bench busy: an existing Runtime or imitation server is running')
        busy=[(c.laddr.port,c.status) for c in psutil.net_connections() if c.laddr and
              c.laddr.port in ports and c.status not in ('TIME_WAIT','FIN_WAIT2')]
        if not busy:return
        if attempt==10 or any(state in ('LISTEN','NONE') for port,state in busy):
            raise RuntimeError('Bench busy: port and state '+str(busy[:3]))
        time.sleep(.5)
require_free_bench()
start=time.monotonic()
watch=here/'watch.log'
def event(*args):
    line=str(round(time.monotonic()-start,2))+' '+' '.join(map(str,args))
    print(line,flush=True)
    with watch.open('a',encoding='utf8') as f:print(line,file=f)
def spawn(argv):
    return subprocess.Popen(list(map(str,argv)),cwd=root,creationflags=subprocess.CREATE_NO_WINDOW,
        stdout=out,stderr=err,stdin=subprocess.DEVNULL)
rt=web=None
client=urllib.request.build_opener(urllib.request.ProxyHandler({}))
count=0
seen=set()
children=set()
def poll():
    global count
    if time.monotonic()-start>110 or (root/'stop').exists():raise RuntimeError('Bench deadline')
    if rt.poll() is not None or (web and web.poll() is not None):raise RuntimeError('Test service exited',rt.poll(),web and web.poll())
    owned={rt.pid}
    if web:
        owned.add(web.pid)
        children.update(psutil.Process(web.pid).children(recursive=True))
        owned.update(p.pid for p in children)
    for c in psutil.net_connections(kind='inet'):
        if c.pid not in owned:continue
        if c.raddr:
            if not ipaddress.ip_address(c.raddr.ip).is_loopback:
                raise RuntimeError('Non-loopback connection detected, aborting')
            count+=1
        if c.status=='LISTEN' or c.type==socket.SOCK_DGRAM:
            record=(c.pid,c.laddr.ip,c.laddr.port,c.status)
            if record not in seen:
                event('listener',*record)
                seen.add(record)
            if c.pid==rt.pid and c.type==socket.SOCK_DGRAM and c.laddr.port>=49152:continue
            if c.laddr.port not in ports or (c.pid!=rt.pid and c.laddr.ip!='127.0.0.1'):raise RuntimeError('Unexpected service')
with (root/'stdout.log').open('wb') as out,(root/'stderr.log').open('wb') as err:
    try:
        rt=spawn([exe,'/restart','/udp:58141','/fastcgi:58142','/telnet:58143'])
        event('Runtime',rt.pid)
        for i in range(50):
            time.sleep(.16)
            poll()
            raw=(root/'stdout.log').read_bytes()
            if b'InModulesImitation=1' in raw and ('ProjectVersion: "'+cfg['version']+'"').encode() in raw:break
        else:raise RuntimeError('No confirmation of emulation')
        event('Imitation=1, isolated project, PLCConnectionsLimit=0')
        web=spawn([nginx,'-p','./','-c','conf/local.conf'])
        event('Web',web.pid)
        # A fresh project may run without writing any events. Wait for the
        # actual loopback service, never for a database file or a fixed delay.
        ready_until=time.monotonic()+30
        while time.monotonic()<ready_until:
            time.sleep(.12)
            poll()
            if not any(port==8045 and addr=='127.0.0.1' for _,addr,port,_ in seen):continue
            try:state=call('GetState')
            except (OSError,json.JSONDecodeError):continue
            except RuntimeError as exc:
                # The loopback HTTP listener can precede project readiness.
                # Retry only this observed GetState response, inside the existing deadline.
                if exc.args!=('GetState',2148270080):raise
                event('Awaiting GetState',exc.args[1])
                continue
            if state.get('projectId') and state.get('projectVersion') is not None:break
        else:raise RuntimeError('Local imitation service did not become ready')
        observe(cfg,poll)
    finally:
        # Only children of this short-lived test are eligible for cleanup.
        if rt and rt.poll() is None:rt.terminate()
        if web and web.poll() is None:
            children.update(psutil.Process(web.pid).children(recursive=True))
            web.terminate()
        for child in children:
            try:
                if child.is_running() and Path(child.exe())==nginx:child.terminate()
            except psutil.NoSuchProcess:pass
        for proc in (rt,web):
            if proc:proc.wait(timeout=6)
        psutil.wait_procs(list(children),timeout=4)
        if any(c.laddr and c.laddr.port in ports and c.status in ('LISTEN','NONE') for c in psutil.net_connections()):
            raise RuntimeError('Check remaining listeners')
        event('Stopped, loopback samples',count)
