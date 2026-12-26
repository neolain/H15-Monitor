"""Harlo H15 Monitor beta 0.32 — local read-only telemetry."""
from bisect import bisect_left
import csv, json, math, os, queue, sqlite3, threading, time, urllib.request, urllib.parse
from datetime import datetime, timezone, timedelta
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog
from tray import Tray
import telemetry_extra as extra
import chip_health as health
import firmware_log as fw
import log_poll
import table_appearance as ta
import chip_analysis as ca
import window_drag
from firmware_log_ui import LogWindow
from chip_health_ui import ChipHistory
from chart_legend import draw_legend, legend_index
from single_instance import InstanceLock, notify_already_running

VERSION='0.32'
ADDRESS_PLACEHOLDER='enter address'
ROOT=Path(os.environ.get('LOCALAPPDATA',str(Path.home()))) / 'Harlo_H15_Monitor'
ROOT.mkdir(parents=True,exist_ok=True)
DB=ROOT/'history.sqlite3'; SETTINGS=ROOT/'settings.json'
ENDPOINTS=('/v2/miner/status','/v2/device/status','/v2/device/info')
POOL_ENDPOINT='/v2/miner/pools'; LOG_ENDPOINT='/v2/logs/history'
BASE_FIELDS=['time','host','status','error','uptime_s','model','firmware','hardware_version','power_w','input_v','fan_mode','target_0_c','target_1_c','fan1_pct','fan2_pct','fan1_rpm','fan2_rpm','vrm_reported_c','board0_api_c','board1_api_c','wifi_dbm','ethernet_up','accepted','rejected','btc_accepted','btc_rejected','ltc_accepted','ltc_rejected','btc_hw_pct','btc_hw_errors','btc_nonces','ltc_hw_pct','ltc_hw_errors','ltc_nonces','btc_best_diff','ltc_best_diff','btc_session_diff','ltc_session_diff','overheat_mode','power_error']
BOARD_FIELDS=['chain_id','hashrate','temp_c','vrm_c','power_w','voltage_v','efficiency','frequency_mhz','chips','mode','target_c']
FIELDS=BASE_FIELDS+[f'{a}_{b}' for a in ('btc','ltc') for b in BOARD_FIELDS]+extra.EXTRA_FIELDS+['btc_set_voltage_mv','ltc_set_voltage_mv','note']+fw.FIELDS+log_poll.FIELDS
CHIP_FIELDS=['time','host','algorithm','chain_id','chip_id','chip_address','domain_id','temperature_c','frequency_mhz','hashrate_raw','effective_hashrate_raw','estimated_hashrate_mhs','hw_errors','hw_rate_1m','hw_1m','shares_1m','verified_nonces','status']+extra.CHIP_EXTRA+health.FIELDS

def now(): return datetime.now().astimezone().isoformat(timespec='seconds')
def first(*args): return next((x for x in args if x is not None),None)
def num(x):
    try:
        y=float(x); return y if math.isfinite(y) else None
    except (TypeError,ValueError): return None

SHARE_FIELDS=('btc_best_diff','btc_session_diff','ltc_best_diff','ltc_session_diff')
SHARE_DISPLAY_OPTIONS=('Full numbers','Abbreviated (K, M, G, T, P)')

def difficulty(value):
    """Read raw numeric difficulty or compact API string without inventing values."""
    from decimal import Decimal, InvalidOperation
    if value is None or isinstance(value,bool):return None
    try:
        text=str(value).strip().replace(',',''); factor=1
        if text and text[-1].upper() in 'KMGTP':
            factor=1000**('KMGTP'.index(text[-1].upper())+1);text=text[:-1]
        n=Decimal(text)*factor
        if not n.is_finite() or n<0:return None
        return int(n) if n==n.to_integral_value() else n
    except (InvalidOperation,ValueError,OverflowError):return None

def format_difficulty(value,compact=False):
    n=difficulty(value)
    if n is None:return '—'
    if compact:
        from decimal import Decimal
        scales=((10**15,'P'),(10**12,'T'),(10**9,'G'),(10**6,'M'),(10**3,'K'))
        for limit,suffix in scales:
            # Promote rounded values such as 999.999M to 1G.
            scaled=Decimal(n)/limit
            if n>=limit or (limit>1000 and scaled>=Decimal('0.999995')):
                if n<limit:scaled=Decimal(1)
                return f'{scaled:,.2f}'.rstrip('0').rstrip('.')+suffix
    return f'{n:,}'

class ShareTracker:
    """Incremental host-scoped records reconstructed from existing saved samples."""
    def __init__(self):self.host=None;self.cursor=0;self.best={}
    def update(self,host,path=None):
        if host!=self.host:self.host=host;self.cursor=0;self.best={}
        with database(DB if path is None else path) as db:
            for ident,payload in db.execute('SELECT id,payload FROM samples WHERE host=? AND id>? ORDER BY id',(host,self.cursor)):
                r=json.loads(payload)
                if r.get('status')=='online':
                    for a in ('btc','ltc'):
                        for key in (a+'_best_diff',a+'_session_diff'):
                            v=difficulty(r.get(key))
                            if v is not None and v>0 and (a not in self.best or v>self.best[a][0]):self.best[a]=(v,r['time'])
                self.cursor=ident
        db.close()
        return self.best

def scale(x,d):
    v=num(x); return None if v is None else v/d

def total(*args):
    vals=[num(x) for x in args]; return sum(x for x in vals if x is not None) if any(x is not None for x in vals) else None

def base_url(host):
    if not isinstance(host,str):raise ValueError('Enter a miner IP or HTTP(S) address only.')
    host=host.strip()
    if not host or host.casefold()==ADDRESS_PLACEHOLDER or any(c.isspace() for c in host):raise ValueError('Enter a miner IP or HTTP(S) address only.')
    p=urllib.parse.urlsplit(host if '://' in host else 'http://'+host)
    if p.scheme not in ('http','https') or not p.hostname or p.username or p.password or p.path not in ('','/') or p.query or p.fragment: raise ValueError('Enter a miner IP or HTTP(S) address only.')
    port=p.port # Validate an explicitly supplied port.
    if port==0:raise ValueError('Enter a valid port.')
    return p.scheme+'://'+p.netloc

def saved_address(value):
    try:base_url(value)
    except (ValueError,TypeError):return ADDRESS_PLACEHOLDER
    return value.strip()

def load_settings(path=None):
    try:conf=json.loads((SETTINGS if path is None else path).read_text())
    except (OSError,ValueError,UnicodeError):return {}
    if not isinstance(conf,dict):return {}
    # Ignore malformed sections while preserving usable saved settings.
    for key in ('preferences','alerts'):
        if not isinstance(conf.get(key),dict):conf[key]={}
    return conf

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

def fetch(host,path,token=''):
    if path not in ENDPOINTS+(POOL_ENDPOINT,LOG_ENDPOINT): raise ValueError('Endpoint not allowed')
    headers={'Accept':'application/json'}
    if token: headers['Authorization']='Bearer '+token
    req=urllib.request.Request(base_url(host)+path,headers=headers,method='GET')
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    with opener.open(req,timeout=10 if path==LOG_ENDPOINT else 5) as response:
        raw=response.read(8_000_001)
        if len(raw)>8_000_000:raise ValueError('API response exceeds 8 MB safety limit')
        obj=json.loads(raw)
    if not isinstance(obj,dict) or obj.get('ok') is False: raise ValueError('Invalid API response')
    result=obj.get('data',obj)
    if not isinstance(result,dict): raise ValueError('Expected JSON object')
    return result

def normalize(m,d=None,i=None,host='',stamp=None,pools=None,logs=None):
    d=d or {}; i=i or {}; stamp=stamp or now()
    if not any(k in m for k in ('chains','power_consumption','current_hashrate','fan_duty_cycle_0')): raise ValueError('Response does not contain miner telemetry')
    row=dict.fromkeys(FIELDS); row.update(time=stamp,host=host,status='online',model=i.get('device_model'),firmware=i.get('firmware_version'),hardware_version=i.get('hardware_version'),uptime_s=first(m.get('uptimeSeconds'),m.get('uptime_seconds'),d.get('uptime_seconds'),d.get('uptimeSeconds'),d.get('uptime_s'),m.get('uptime_s')),power_w=m.get('power_consumption'),input_v=m.get('input_voltage'),fan_mode={0:'Auto',1:'Manual'}.get(num(m.get('fan_mode'))),target_0_c=first(m.get('target_temp_0'),m.get('target_temp')),target_1_c=first(m.get('target_temp_1'),m.get('target_temp')),fan1_pct=first(m.get('fan_duty_cycle_0'),m.get('fan_duty_cycle')),fan2_pct=m.get('fan_duty_cycle_1'),fan1_rpm=m.get('fan_speed_rpm'),fan2_rpm=m.get('fan_speed_rpm_1'),vrm_reported_c=m.get('temp_vcore'),board0_api_c=m.get('temp_board'),board1_api_c=m.get('temp_board_1'),wifi_dbm=d.get('wifi_rssi'),ethernet_up=d.get('eth_link_up'),accepted=m.get('shares_accepted'),rejected=m.get('shares_rejected'),overheat_mode=m.get('overheat_mode'),power_error=first(m.get('power_error'),m.get('power_fault')))
    chains=m.get('chains') or []; alg_by_id={}
    for a,suffix,algorithm,div in [('btc','Btc','sha256d',1e12),('ltc','Ltc','scrypt',1e9)]:
        for field,key in [('hw_pct','hwRate'),('hw_errors','hwNumber'),('nonces','nonceNumber'),('best_diff','bestDiff'),('session_diff','bestSessionDiff')]: row[f'{a}_{field}']=m.get(key+suffix)
        for label in ('accepted','rejected'): row[f'{a}_{label}']=total(*(m.get(f'shares_{label}_{a}_{j}') for j in (0,1)))
        boards=[b for b in chains if isinstance(b,dict) and b.get('algorithm')==algorithm]
        for b in boards: alg_by_id[str(b.get('id'))]=a.upper()
        if len(boards)!=1: continue # avoid conflating multiple boards
        b=boards[0]; cid=b.get('id'); rate=scale(b.get('hashrate'),div); p=num(b.get('power_w')); efficiency=num(b.get('efficiency'))
        mode=next((w.get('current_mode') for w in (m.get('work_modes') or []) if isinstance(w,dict) and w.get('algorithm')==algorithm),None)
        vals={'chain_id':cid,'hashrate':rate,'temp_c':b.get('temp'),'vrm_c':b.get('power_temp'),'power_w':p,'voltage_v':scale(b.get('volt_mv'),1000),'efficiency':efficiency*(1000 if a=='ltc' else 1) if efficiency is not None else (p/rate if p is not None and rate else None),'frequency_mhz':first(b.get('frequency'),b.get('freq_mhz'),m.get(f'freq_chain_{cid}')),'chips':b.get('chips'),'mode':mode,'target_c':first(m.get(f'target_temp_{cid}'),m.get('target_temp'))}
        row.update({f'{a}_{k}':v for k,v in vals.items()});row[a+'_set_voltage_mv']=first(b.get('set_voltage_mv'),m.get(f'volt_chain_{cid}_set_mv'))
    extra.add_extra(row,m,pools,logs)
    fw.add_state(row,m)
    chips=[]
    for c in m.get('chips') or []:
        if not isinstance(c,dict): continue
        chips.append(dict(time=stamp,host=host,algorithm=alg_by_id.get(str(c.get('chain_id'))),chain_id=c.get('chain_id'),chip_id=c.get('chip_id'),chip_address=first(c.get('chip_address_hex'),c.get('chip_address')),domain_id=c.get('domain_id'),temperature_c=c.get('temperature') if alg_by_id.get(str(c.get('chain_id')))!='LTC' else None,frequency_mhz=c.get('frequency'),hashrate_raw=c.get('hashrate'),effective_hashrate_raw=c.get('effective_hashrate'),estimated_hashrate_mhs=c.get('estimated_hashrate_mhs'),hw_errors=first(c.get('tune_error_count'),c.get('hardware_errors')),hw_rate_1m=c.get('hw_rate_1m'),hw_1m=c.get('hw_1m'),shares_1m=c.get('shares_1m'),verified_nonces=c.get('verified_nonces'),status=c.get('status')))
        chips[-1].update({k:c.get(k) for k in extra.CHIP_EXTRA if k not in ('hardware_errors_reported','voltage_v')})
        chips[-1].update(hardware_errors_reported=c.get('hardware_errors'),voltage_v=c.get('voltage') if c.get('has_real_volt') is True else None)
        health.enrich(chips[-1],row)
    return row,chips

def database(path=DB):
    db=sqlite3.connect(path,timeout=10); db.execute('PRAGMA journal_mode=WAL'); db.execute('CREATE TABLE IF NOT EXISTS samples(id INTEGER PRIMARY KEY, stamp TEXT, host TEXT, payload TEXT)'); db.execute('CREATE INDEX IF NOT EXISTS sample_stamp ON samples(host,stamp)'); db.execute('CREATE TABLE IF NOT EXISTS chips(sample_id INTEGER,payload TEXT)'); db.execute('CREATE INDEX IF NOT EXISTS chip_sample ON chips(sample_id)'); fw.init(db); ca.init_notes(db); db.commit(); return db

def record(row,chips,path=DB,firmware_data=None,track_firmware=False):
    with database(path) as db:
        if track_firmware and row.get('status')=='online':
            fw.save(db,row,firmware_data)
            if row.get('miner_restart'):row['note']=' | '.join(filter(None,[row.get('note'),'Miner restart detected']))
        cur=db.execute('INSERT INTO samples(stamp,host,payload) VALUES(?,?,?)',(row['time'],row['host'],json.dumps(row,allow_nan=False)))
        db.executemany('INSERT INTO chips VALUES(?,?)',[(cur.lastrowid,json.dumps(c,allow_nan=False)) for c in chips])
    db.close()

def history(host,hours):
    with database() as db:
        rows=[json.loads(r[0]) for r in db.execute('SELECT payload FROM samples WHERE host=? AND julianday(stamp)>=julianday(?) ORDER BY id DESC LIMIT 100000',(host,(datetime.now(timezone.utc)-timedelta(hours=hours)).isoformat()))]
    db.close(); cutoff=time.time()-hours*3600
    return [r for r in reversed(rows) if datetime.fromisoformat(r['time']).timestamp()>=cutoff]

def export(path,host,chip=False):
    with database() as db, open(path,'w',newline='',encoding='utf-8-sig') as f:
        w=csv.DictWriter(f,fieldnames=CHIP_FIELDS if chip else FIELDS,extrasaction='ignore'); w.writeheader()
        sql='SELECT c.payload FROM chips c JOIN samples s ON s.id=c.sample_id WHERE s.host=? ORDER BY s.id' if chip else 'SELECT payload FROM samples WHERE host=? ORDER BY id'
        for (payload,) in db.execute(sql,(host,)): w.writerow(json.loads(payload))
    db.close()

def export_pools(path,host):
    fields=['time','host','id','slot','algo','role','enabled','weight','state','using_backup','configured_host','configured_port','backup_host','backup_port','pool_host','port','difficulty','hashrate_hs','accepted','rejected','stale','dropped','unknown','queue_depth','epoch','job_age_ms','submit_latency_ms','last_error']
    with database() as db, open(path,'w',newline='',encoding='utf-8-sig') as f:
        w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore');w.writeheader()
        for (payload,) in db.execute('SELECT payload FROM samples WHERE host=? ORDER BY id',(host,)):
            r=json.loads(payload)
            for pool in json.loads(r.get('pool_details') or '[]'):
                w.writerow(dict(pool,pool_host=pool.get('host'),time=r['time'],host=r['host']))
    db.close()

def fmt(x,unit='',digits=1):
    if x is None or x=='': return '—'
    if isinstance(x,bool): return 'Yes' if x else 'No'
    if isinstance(x,(int,float)): return f'{x:,.{digits}f}{unit}'
    return str(x)

# THOR OS green theme, matched to the supplied H15 dashboard screenshot.
BG='#0b100c'; PANEL='#141e19'; FG='#e3ecdf'; MUTED='#a6b6a7'; ACC='#a7d88d'
BORDER='#303e33'; SELECTED='#293b2b'; HOVER='#223127'; FIELD='#0f1712'
TEAL='#70d6c2'; BTC_COLOR=ACC; LTC_COLOR='#b99bea'; WARN='#e6ad65'
GRAPH_BG='#101a14'; GRID='#2b3d32'
GRAPH_SERIES={
    'Temperatures': [('btc_temp_c','BTC board'),('ltc_temp_c','LTC board'),('btc_vrm_c','BTC VRM'),('ltc_vrm_c','LTC VRM'),('target_0_c','Target 0'),('target_1_c','Target 1')],
    'Fans (%)': [('fan1_pct','Fan 1'),('fan2_pct','Fan 2')],
    'Fan RPM': [('fan1_rpm','Fan 1'),('fan2_rpm','Fan 2')],
    'Power': [('power_w','Reported total'),('btc_power_w','BTC'),('ltc_power_w','LTC')],
    'BTC hashrate': [('btc_hashrate','TH/s')],
    'LTC hashrate': [('ltc_hashrate','GH/s')],
    'Hardware errors (%)': [('btc_hw_pct','BTC'),('ltc_hw_pct','LTC')],
    'BTC best shares': [('btc_best_diff','BTC all-time'),('btc_session_diff','BTC session')],
    'LTC best shares': [('ltc_best_diff','LTC all-time'),('ltc_session_diff','LTC session')],
}
GRAPH_FORMAT={'Temperatures':(' °C',1),'Fans (%)':('%',1),'Fan RPM':(' RPM',0),'Power':(' W',1),'BTC hashrate':(' TH/s',2),'LTC hashrate':(' GH/s',3),'Hardware errors (%)':('%',2),'BTC best shares':('',0),'LTC best shares':('',0)}
GRAPH_COLORS=['#79c8ed','#e7b66a','#ef9875','#d6a0e8','#a7d88d','#6ed1c0']
GRAPH_PALETTES={
    'Temperatures':GRAPH_COLORS,
    'Fans (%)':[ACC,TEAL], 'Fan RPM':[ACC,TEAL],
    'Power':[TEAL,BTC_COLOR,LTC_COLOR],
    'BTC hashrate':[BTC_COLOR], 'LTC hashrate':[LTC_COLOR],
    'Hardware errors (%)':[BTC_COLOR,LTC_COLOR],
    'BTC best shares':[BTC_COLOR,TEAL], 'LTC best shares':[LTC_COLOR,'#e7b66a'],
}

for mode,(series,unit,digits) in extra.GRAPHS.items():
    GRAPH_SERIES[mode]=series;GRAPH_FORMAT[mode]=(unit,digits);GRAPH_PALETTES[mode]=GRAPH_COLORS[:len(series)]

for mode,series,unit in [('Tuning frequency',[('btc_frequency_mhz','BTC'),('ltc_frequency_mhz','LTC')],' MHz'),('Tuning set voltage',[('btc_set_voltage_mv','BTC'),('ltc_set_voltage_mv','LTC')],' mV')]:
    extra.GRAPHS[mode]=(series,unit,0);GRAPH_SERIES[mode]=series;GRAPH_FORMAT[mode]=(unit,0);GRAPH_PALETTES[mode]=[BTC_COLOR,LTC_COLOR]

for mode,series,unit in [('Register errors (BTC 1m)',[('btc_register_hw_1m','BTC register errors')],' errors'),('Register error rate (BTC 1m)',[('btc_register_hw_rate_1m','BTC register HW rate')],'%'),('Algorithm HW counters',[('btc_hw_errors','BTC global HW'),('ltc_hw_errors','LTC global HW')],' errors')]:
    extra.GRAPHS[mode]=(series,unit,2 if unit=='%' else 0);GRAPH_SERIES[mode]=series;GRAPH_FORMAT[mode]=(unit,2 if unit=='%' else 0);GRAPH_PALETTES[mode]=GRAPH_COLORS[:len(series)]

def display_temp(value, unit):
    v=num(value)
    return None if v is None else (v*9/5+32 if unit=='F' else v)

def display_time(stamp, clock, seconds=True, date=False):
    dt=datetime.fromisoformat(stamp).astimezone() if isinstance(stamp,str) else datetime.fromtimestamp(stamp).astimezone()
    pattern=('%Y-%m-%d ' if date else '')+('%I:%M' if clock=='12' else '%H:%M')+(':%S' if seconds else '')+(' %p' if clock=='12' else '')
    return dt.strftime(pattern)

def display_uptime(value, mode):
    v=num(value)
    if v is None:return '—'
    if mode=='seconds':return fmt(v,' s',0)
    h,rem=divmod(max(0,int(v)),3600);m,s=divmod(rem,60)
    return f'{h:,}h {m:02d}m {s:02d}s'

ALERT_RULES=[('vrm','Maximum VRM','vrm_reported_c','max','°C'),('fan1_min','Fan 1 minimum','fan1_rpm','min','RPM'),('fan1_max','Fan 1 maximum','fan1_rpm','max','RPM'),('fan2_min','Fan 2 minimum','fan2_rpm','min','RPM'),('fan2_max','Fan 2 maximum','fan2_rpm','max','RPM'),('btc_min','BTC minimum hashrate','btc_hashrate','min','TH/s'),('btc_max','BTC maximum hashrate','btc_hashrate','max','TH/s'),('ltc_min','LTC minimum hashrate','ltc_hashrate','min','GH/s'),('ltc_max','LTC maximum hashrate','ltc_hashrate','max','GH/s')]

def alert_hits(row,limits):
    if row.get('status')!='online':return {}
    hits={}
    for name,label,key,direction,unit in ALERT_RULES:
        threshold=num(limits.get(name));v=num(row.get(key))
        if name=='vrm':
            values=[num(row.get(k)) for k in ('vrm_reported_c','btc_vrm_c','ltc_vrm_c')];v=max((x for x in values if x is not None),default=None)
        if threshold is not None and v is not None and (v>=threshold if direction=='max' else v<=threshold):hits[name]=(label,v,threshold,unit)
    return hits

def sort_history(rows,key=None,descending=False):
    if key is None:return list(reversed(rows))
    def present(r):return difficulty(r.get(key)) is not None if key in SHARE_FIELDS else r.get(key) is not None and r.get(key)!=''
    valid=[r for r in rows if present(r)];missing=[r for r in rows if not present(r)]
    def value(r):
        v=r[key]
        if key=='time':return datetime.fromisoformat(v).timestamp()
        if key in SHARE_FIELDS:return difficulty(v) if difficulty(v) is not None else float('inf')
        if key in ('note','status') or key in extra.TEXT_FIELDS:return str(v).casefold()
        return num(v) if num(v) is not None else float('inf')
    return sorted(valid,key=value,reverse=descending)+missing

def nearest_sample(times, target):
    """Nearest original sample, not nearest downsampled chart vertex."""
    if not times:return None
    i=bisect_left(times,target)
    if i==0:return 0
    if i==len(times):return i-1
    return i-1 if target-times[i-1]<=times[i]-target else i

def chart_value(row,key):
    return num(row.get(key)) if row.get('status')=='online' else None

def apply_theme(root):
    style=ttk.Style(root); style.theme_use('clam')
    style.configure('.',background=BG,foreground=FG,fieldbackground=FIELD,
                    bordercolor=BORDER,lightcolor=BORDER,darkcolor=BORDER,
                    troughcolor=FIELD,focuscolor=ACC)
    style.configure('TFrame',background=BG)
    style.configure('TLabel',background=BG,foreground=FG)
    style.configure('Card.TFrame',background=PANEL)
    style.configure('Card.TLabel',background=PANEL,foreground=FG)
    style.configure('Card.TLabelframe',background=PANEL,bordercolor=BORDER,
                    lightcolor=BORDER,darkcolor=BORDER,borderwidth=1,relief='solid')
    style.configure('Card.TLabelframe.Label',background=PANEL,foreground=ACC,font=('Segoe UI',10,'bold'))
    style.configure('TButton',background=PANEL,foreground=FG,padding=(10,5),borderwidth=1,relief='flat')
    style.map('TButton',background=[('disabled',FIELD),('pressed',SELECTED),('active',HOVER)],
              foreground=[('disabled',MUTED)],bordercolor=[('focus',ACC),('active',ACC)])
    style.configure('Accent.TButton',background=ACC,foreground=BG,lightcolor=ACC,darkcolor=ACC,bordercolor=ACC,padding=(10,5))
    style.map('Accent.TButton',background=[('disabled',FIELD),('pressed','#8dbe74'),('active','#bce7a3')],
              foreground=[('disabled',MUTED)],lightcolor=[('active','#bce7a3')],darkcolor=[('active','#bce7a3')])
    style.configure('Connected.TButton',background=ACC,foreground=BG,lightcolor=ACC,darkcolor=ACC,bordercolor=ACC,padding=(10,5))
    style.map('Connected.TButton',background=[('disabled',ACC)],foreground=[('disabled',BG)],lightcolor=[('disabled',ACC)],darkcolor=[('disabled',ACC)])
    # Clam's checkbox indicator has its own colors, independent of the
    # widget background. Override both default and state-dependent colors.
    style.configure('TCheckbutton',background=BG,foreground=FG,focuscolor=ACC,
                    indicatorbackground=FIELD,indicatorforeground=BG,
                    upperbordercolor=MUTED,lowerbordercolor=MUTED)
    style.map('TCheckbutton',
              background=[('disabled',BG),('pressed',SELECTED),('active',HOVER)],
              foreground=[('disabled',MUTED),('!disabled',FG)],
              indicatorbackground=[('disabled','selected',SELECTED),('disabled',FIELD),
                                   ('pressed','selected','#8dbe74'),('active','selected','#bce7a3'),
                                   ('selected',ACC),('alternate',TEAL),('pressed',SELECTED),
                                   ('active',HOVER),('!selected',FIELD)],
              indicatorforeground=[('disabled',MUTED),('selected',BG),('alternate',BG)],
              upperbordercolor=[('disabled',BORDER),('active',ACC),('focus',ACC),('selected',ACC)],
              lowerbordercolor=[('disabled',BORDER),('active',ACC),('focus',ACC),('selected',ACC)])
    style.configure('TEntry',fieldbackground=FIELD,insertcolor=FG,padding=5,selectbackground=SELECTED,selectforeground=FG)
    style.map('TEntry',bordercolor=[('focus',ACC)],lightcolor=[('focus',ACC)],darkcolor=[('focus',ACC)])
    style.configure('Treeview',background=PANEL,fieldbackground=PANEL,foreground=FG,rowheight=26,borderwidth=1,relief='flat')
    style.configure('Treeview.Heading',background=HOVER,foreground=ACC,relief='flat',padding=(6,6))
    style.map('Treeview.Heading',background=[('active',SELECTED)])
    style.map('Treeview',background=[('selected',SELECTED)],foreground=[('selected',FG)])
    style.configure('TNotebook',background=BG,bordercolor=BORDER,lightcolor=BG,darkcolor=BG,tabmargins=(0,0,0,0),borderwidth=1)
    style.configure('TNotebook.Tab',background=PANEL,foreground=MUTED,padding=(14,7),bordercolor=BORDER,lightcolor=PANEL,darkcolor=PANEL,focuscolor=ACC)
    style.map('TNotebook.Tab',background=[('selected',SELECTED),('active',HOVER),('!selected',PANEL)],foreground=[('selected',ACC),('active',FG),('!selected',MUTED)],lightcolor=[('selected',SELECTED),('active',HOVER),('!selected',PANEL)],darkcolor=[('selected',SELECTED),('active',HOVER),('!selected',PANEL)],bordercolor=[('selected',ACC),('!selected',BORDER)])
    style.configure('TCombobox',background=FIELD,fieldbackground=FIELD,foreground=FG,arrowcolor=ACC,bordercolor=BORDER,lightcolor=FIELD,darkcolor=FIELD,selectbackground=SELECTED,selectforeground=FG,padding=5)
    style.map('TCombobox',fieldbackground=[('readonly',FIELD)],foreground=[('readonly',FG)],background=[('active',HOVER),('readonly',FIELD)],selectbackground=[('readonly',FIELD)],selectforeground=[('readonly',FG)],bordercolor=[('focus',ACC)])
    style.configure('TScrollbar',background=SELECTED,troughcolor=FIELD,arrowcolor=MUTED,bordercolor=BORDER,lightcolor=SELECTED,darkcolor=SELECTED)
    # Also theme classic Tk widgets and dropdown popups, not native OS dialogs.
    for option,value in {'*background':BG,'*foreground':FG,'*insertBackground':FG,
                         '*selectBackground':SELECTED,'*selectForeground':FG,
                         '*TCombobox*Listbox.background':FIELD,'*TCombobox*Listbox.foreground':FG,
                         '*TCombobox*Listbox.selectBackground':SELECTED,'*TCombobox*Listbox.selectForeground':ACC}.items():
        root.option_add(option,value)
    return style

def windows_colorref(color):
    """Convert Tk #RRGGBB to Windows COLORREF (0x00BBGGRR)."""
    rgb=int(color.lstrip('#'),16)
    return ((rgb & 255)<<16) | (rgb & 0xff00) | ((rgb>>16)&255)


def set_caption_attributes(set_attribute):
    """Use supported native DWM attributes; older Windows gets dark mode."""
    if not set_attribute(20,1):  # DWMWA_USE_IMMERSIVE_DARK_MODE
        set_attribute(19,1)  # compatibility with older Windows 10 builds
    # Windows 11 custom caption, text and border colors. Each may independently
    # be unsupported on older Windows, so leave the native fallback in place.
    set_attribute(35,windows_colorref(PANEL))
    set_attribute(36,windows_colorref(FG))
    set_attribute(34,windows_colorref(BORDER))


def apply_native_caption(root):
    """Theme the real top-level Windows HWND, not Tk's inner client HWND."""
    if os.name!='nt':return
    try:
        import ctypes
        from ctypes import wintypes
        user32=ctypes.WinDLL('user32',use_last_error=True)
        dwmapi=ctypes.WinDLL('dwmapi',use_last_error=True)
        get_ancestor=user32.GetAncestor
        get_ancestor.argtypes=(wintypes.HWND,wintypes.UINT)
        get_ancestor.restype=wintypes.HWND
        hwnd=get_ancestor(root.winfo_id(),2)  # GA_ROOT: Tk's native wrapper
        if not hwnd:return
        setter=dwmapi.DwmSetWindowAttribute
        setter.argtypes=(wintypes.HWND,wintypes.DWORD,ctypes.c_void_p,wintypes.DWORD)
        setter.restype=ctypes.c_long  # HRESULT
        def set_attribute(attribute,value):
            data=wintypes.DWORD(value)
            return setter(hwnd,attribute,ctypes.byref(data),ctypes.sizeof(data))==0
        set_caption_attributes(set_attribute)
    except (OSError,AttributeError,tk.TclError):
        # An unavailable desktop composition API must never prevent monitoring.
        return


def install_native_caption(root):
    if os.name!='nt':return
    # Tk creates its outer native window on mapping. Reapply if remapped,
    # while retaining the OS-managed title bar, resizing and window controls.
    def mapped(event):
        if event.widget is root:root.after_idle(lambda:apply_native_caption(root))
    root.bind('<Map>',mapped,add='+')
    root.after_idle(lambda:apply_native_caption(root))



def startup_size(preferred_width, preferred_height, work_width, work_height, scale=1.0):
    """Bound client size to usable desktop, reserving native window chrome."""
    max_width=max(1,work_width-round(24*scale))
    max_height=max(1,work_height-round(64*scale))
    return min(preferred_width,max_width),min(preferred_height,max_height)


def desktop_work_area(root):
    """Primary Windows work area excludes the taskbar; fallback to Tk screen."""
    if os.name=='nt':
        try:
            import ctypes
            from ctypes import wintypes
            rect=wintypes.RECT()
            user32=ctypes.WinDLL('user32',use_last_error=True)
            spi=user32.SystemParametersInfoW
            spi.argtypes=(wintypes.UINT,wintypes.UINT,ctypes.c_void_p,wintypes.UINT)
            spi.restype=wintypes.BOOL
            if spi(0x0030,0,ctypes.byref(rect),0): # SPI_GETWORKAREA
                return rect.left,rect.top,rect.right-rect.left,rect.bottom-rect.top
        except (OSError,AttributeError):pass
    return 0,0,root.winfo_screenwidth(),root.winfo_screenheight()


class DarkScrollbar(tk.Canvas):
    """Draw our own track and thumb: no native theme/state color changes."""
    def __init__(self,parent,target,orient='vertical'):
        self.orient=orient
        kwargs={'bg':FIELD,'highlightthickness':0,'borderwidth':0,'takefocus':0}
        if orient=='horizontal':kwargs.update(height=14)
        else:kwargs.update(width=14)
        super().__init__(parent,**kwargs)
        self.target=target;self.first=0.;self.last=1.;self.drag=None
        self.bind('<Configure>',lambda e:self.redraw())
        self.bind('<Button-1>',self.press)
        self.bind('<B1-Motion>',self.move)
        self.bind('<ButtonRelease-1>',lambda e:setattr(self,'drag',None))
    def set(self,first,last):
        self.first=float(first);self.last=float(last);self.redraw()
    def bounds(self):
        span=max(1,(self.winfo_width() if self.orient=='horizontal' else self.winfo_height())-4)
        size=min(span,max(20,span*(self.last-self.first)))
        travel=span-size
        start=2+travel*(self.first/max(1e-12,1-(self.last-self.first))) if travel>0 else 2
        return start,start+size,travel
    def redraw(self):
        self.delete('all');w=self.winfo_width();h=self.winfo_height()
        self.create_rectangle(0,0,max(0,w-1),max(0,h-1),outline=BORDER,fill=FIELD)
        a,b,_=self.bounds()
        if self.orient=='horizontal':
            self.create_rectangle(a,3,b,max(3,h-3),outline='',fill='#405643')
        else:self.create_rectangle(3,a,max(3,w-3),b,outline='',fill='#405643')
    def press(self,event):
        a,b,travel=self.bounds()
        pos=event.x if self.orient=='horizontal' else event.y
        if a<=pos<=b:
            self.drag=(pos,self.first,travel,self.last-self.first)
        else:
            if self.orient=='horizontal':self.target.xview_scroll(-1 if pos<a else 1,'pages')
            else:self.target.yview_scroll(-1 if pos<a else 1,'pages')
    def move(self,event):
        if self.drag is None:return
        pos=event.x if self.orient=='horizontal' else event.y
        start,first,travel,visible=self.drag
        if travel>0:
            value=max(0,min(1-visible,first+(pos-start)*(1-visible)/travel))
            if self.orient=='horizontal':self.target.xview_moveto(value)
            else:self.target.yview_moveto(value)


class LiveViewport:
    """Scroll only on overflow; schedule one layout pass per resize burst."""
    def __init__(self,parent):
        self.parent=parent;self.pending=None;self.visible=False
        parent.columnconfigure(0,weight=1);parent.rowconfigure(0,weight=1)
        self.canvas=tk.Canvas(parent,bg=BG,highlightthickness=0,borderwidth=0,yscrollincrement=16);self.canvas._window_drag_background=True
        self.scroll=DarkScrollbar(parent,self.canvas)
        self.canvas.configure(yscrollcommand=self.scroll.set)
        self.canvas.grid(row=0,column=0,sticky='nsew')
        self.content=ttk.Frame(self.canvas)
        self.window=self.canvas.create_window(0,0,window=self.content,anchor='nw')
        self.content.bind('<Configure>',self.schedule)
        self.canvas.bind('<Configure>',self.schedule)
        parent.bind('<Map>',self.schedule,add='+')
    def schedule(self,event=None):
        if self.pending is None:self.pending=self.parent.after_idle(self.layout)
    def layout(self):
        self.pending=None
        if not self.canvas.winfo_exists() or not self.canvas.winfo_ismapped():return
        width=self.canvas.winfo_width();height=self.canvas.winfo_height()
        if width<=1 or height<=1:return
        self.canvas.itemconfigure(self.window,width=width)
        required=self.content.winfo_reqheight()
        need=required>height
        if need!=self.visible:
            self.visible=need
            if need:self.scroll.grid(row=0,column=1,sticky='ns',padx=(3,0))
            else:self.scroll.grid_remove()
        self.canvas.configure(scrollregion=(0,0,width,max(required,height)))
        if not need:self.canvas.yview_moveto(0)
    def wheel(self,event):
        if not self.visible:return
        delta=getattr(event,'delta',0)
        direction=-1 if delta>0 or getattr(event,'num',0)==4 else 1
        self.canvas.yview_scroll(direction*max(1,abs(delta)//120),'units')
        return 'break'


class ChipTable:
    """Overflow-aware dark scrollbar and stable live rows."""
    def __init__(self,parent,columns,name=None,prefs=None,widths=None):
        self.frame=ttk.Frame(parent)
        self.frame.pack(fill='both',expand=True,pady=8)
        self.frame.columnconfigure(0,weight=1)
        self.frame.rowconfigure(0,weight=1)
        self.tree=ttk.Treeview(self.frame,columns=columns,show='headings')
        self.tree.grid(row=0,column=0,sticky='nsew')
        self.appearance=ta.Appearance(self.tree,name,prefs,widths)
        self.scroll=DarkScrollbar(self.frame,self.tree)
        self.visible=False;self.pending=None
        self.tree.configure(yscrollcommand=self.changed)
        self.hscroll=DarkScrollbar(self.frame,self.tree,orient='horizontal');self.tree.configure(xscrollcommand=self.horizontal_changed)
        self.tree.bind('<Configure>',self.schedule,add='+')
        self.tree.bind('<Map>',self.schedule,add='+')
        self.frame.bind('<Destroy>',self.cleanup,add='+')
        for widget in (self.tree,self.scroll):
            for event in ('<MouseWheel>','<Button-4>','<Button-5>'):
                widget.bind(event,self.wheel)
    def cleanup(self,event):
        if event.widget==self.frame and self.pending is not None:
            self.frame.after_cancel(self.pending);self.pending=None
    def horizontal_changed(self,first,last):
        self.hscroll.set(first,last)
        if float(first)>1e-9 or float(last)<1-1e-9:self.hscroll.grid(row=1,column=0,sticky='ew')
        else:self.hscroll.grid_remove()
    def changed(self,first,last):
        self.scroll.set(first,last)
        self.schedule()
    def schedule(self,event=None):
        if self.pending is None:self.pending=self.frame.after_idle(self.layout)
    def layout(self):
        self.pending=None
        if not self.tree.winfo_ismapped():return
        first,last=self.tree.yview()
        need=bool(self.tree.get_children()) and (first>1e-9 or last<1-1e-9)
        if need!=self.visible:
            self.visible=need
            if need:self.scroll.grid(row=0,column=1,sticky='ns',padx=(3,0))
            else:self.scroll.grid_remove()
    def wheel(self,event):
        delta=getattr(event,'delta',0)
        if delta or getattr(event,'num',0) in (4,5):
            direction=-1 if delta>0 or getattr(event,'num',0)==4 else 1
            self.tree.yview_scroll(direction*max(1,abs(delta)//120),'units')
        return 'break'
    def update(self,chips):
        tree=self.tree;old=list(tree.get_children());existing=set(old)
        fraction=tree.yview()[0]
        top=old[min(len(old)-1,round(fraction*len(old)))] if old else None
        wanted=[];counts={}
        for c in chips:
            key=json.dumps([c.get(k) for k in ('algorithm','chain_id','chip_id')],separators=(',',':'))
            count=counts.get(key,0);counts[key]=count+1
            iid=key+':'+str(count);wanted.append(iid)
            values=[fmt(health.display_rate(c.get(k),c.get('algorithm')),unit=' '+health.display_rate_unit(c.get('algorithm')),digits=3) if k=='rate_ghs' or (k=='effective_hashrate_raw' and c.get('algorithm')=='BTC') else fmt(c.get(k),digits=3 if k in ('voltage_v','rate_ghs') else 2 if k.startswith('hw_pct_') or k in ('hw_since_boot_pct','hw_rate_1m','hw_rate','effective_hashrate_raw','rate_window_seconds') else 1 if k=='temperature_c' else 0) for k in tree['columns']]
            if iid in existing:tree.item(iid,values=values,tags=(c.get('health') or '',))
            else:tree.insert('','end',iid=iid,values=values,tags=(c.get('health') or '',))
        removed=existing-set(wanted)
        if removed:tree.delete(*removed)
        if list(tree.get_children())!=wanted:
            for i,iid in enumerate(wanted):tree.move(iid,'',i)
        if old!=wanted and wanted:
            tree.yview_moveto(wanted.index(top)/len(wanted) if top in wanted else fraction)
        self.appearance.restripe();self.schedule()


ICON_DIR=Path(__file__).resolve().parent


def initialize_process_identity():
    """Give the Windows taskbar a stable identity distinct from Python."""
    if os.name=='nt':
        try:
            import ctypes
            fn=ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
            fn.argtypes=[ctypes.c_wchar_p];fn.restype=ctypes.c_long
            fn('Harlo.H15.Monitor')
        except (OSError,AttributeError):pass


def install_app_icon(root):
    """Use a native multi-size ICO on Windows, PNG elsewhere or as fallback."""
    if os.name=='nt':
        try:
            root.iconbitmap(default=str(ICON_DIR/'Harlo_H15.ico'))
            return True
        except (tk.TclError,OSError):pass
    try:
        root._h15_icon=tk.PhotoImage(master=root,file=str(ICON_DIR/'Harlo_H15.png'))
        root.iconphoto(True,root._h15_icon)
        return True
    except (tk.TclError,OSError):return False


class App:
    def __init__(self,root):
        self.root=root; root.title('Harlo H15 Monitor — beta '+VERSION); root.withdraw(); root.configure(bg=BG); window_drag.install(root)
        self.q=queue.Queue(); self.stop=None; self.thread=None; self.last=None; self.note_queue=queue.Queue(); self.host=''; self.rows=[]; self.session=0
        conf=load_settings()
        self.last_success_host=saved_address(conf.get('last_success_host'))
        if self.last_success_host==ADDRESS_PLACEHOLDER:self.last_success_host=''
        self.auto_connect_id=None
        self.ip=tk.StringVar(value=saved_address(conf.get('host'))); self.interval=tk.StringVar(value=str(conf.get('interval',5))); self.token=tk.StringVar(); self.status=tk.StringVar(value='Disconnected'); self.range=tk.StringVar(value='1 hour'); self.graph=tk.StringVar(value='Temperatures'); self.alert=tk.StringVar(value=str(conf.get('alert',90))); self.alerted=False
        self.prefs={'temp': 'C','uptime':'seconds','clock':'24','minimize_tray':True,'close_tray':False,'share_display':SHARE_DISPLAY_OPTIONS[0],'startup_grace_s':180,'auto_connect':True};self.prefs.update(conf.get('preferences',{}));self.prefs.update(ta.config(self.prefs));self.prefs.update(ca.config(self.prefs));self.column_widths=conf.get('column_widths') if isinstance(conf.get('column_widths'),dict) else {};self.field_rows=[];self.limits={'vrm':num(conf.get('alert',90))};self.limits.update(conf.get('alerts',{}));self.active_alerts=set();self.alert_log=[];self.sort_key=None;self.sort_desc=False;self.latest_chips=[];self.dialogs={};self.tray=Tray(ICON_DIR/'Harlo_H15.ico');self.hidden=False;self.exiting=False;self.tick_id=None;self.chip_sort_key=None;self.chip_sort_desc=False
        self.share_tracker=ShareTracker()
        apply_theme(root);ta.style(root,self.prefs); install_app_icon(root); install_native_caption(root); self.chart_state=None; self.hover_pos=None;self.chart_states={};self.hover_canvas=None;self.hidden_series={};self.legend_bounds={}
        bar=ttk.Frame(root,padding=10);bar.pack(fill='x'); ttk.Label(bar,text='HARLO H15  /  MONITOR',font=('Segoe UI',17,'bold'),foreground=ACC).pack(side='left'); ttk.Label(bar,text='READ ONLY  •  beta '+VERSION,foreground=MUTED).pack(side='right')
        conn=ttk.Frame(root,padding=(10,0,10,8));conn.pack(fill='x'); ttk.Label(conn,text='Miner IP').pack(side='left');self.ip_entry=ttk.Entry(conn,textvariable=self.ip,width=20);self.ip_entry.pack(side='left',padx=5);self.ip_entry.bind('<FocusIn>',self.address_focus_in);self.ip_entry.bind('<FocusOut>',self.address_focus_out);ttk.Label(conn,text='Poll (s)').pack(side='left');ttk.Combobox(conn,textvariable=self.interval,values=['3','5','10','15','30','60'],width=5,state='readonly').pack(side='left',padx=5);self.connect_button=ttk.Button(conn,text='Connect',command=self.connect,style='Accent.TButton',width=15);self.connect_button.pack(side='left');ttk.Button(conn,text='Disconnect',command=self.disconnect).pack(side='left',padx=5);ttk.Label(conn,textvariable=self.status,foreground=ACC).pack(side='right')
        tabs=ttk.Notebook(root);tabs.pack(fill='both',expand=True,padx=10,pady=5); live=ttk.Frame(tabs,padding=10);hist=ttk.Frame(tabs,padding=10);chip=ttk.Frame(tabs,padding=10);tabs.add(live,text='Live dashboard');tabs.add(hist,text='History & graphs');tabs.add(chip,text='ASIC chips'); diag=ttk.Frame(tabs,padding=10);tabs.add(diag,text='Pools & diagnostics')
        self.live_view=LiveViewport(live)
        live_canvas=self.live_view.canvas;live_content=self.live_view.content
        self.diag_view=LiveViewport(diag)
        def scroll_view(event):
            # Toplevel bindings are scoped to this window, unlike bind_all.
            # Also check the actual pointer: some Tk/Windows versions deliver
            # wheel events to the focused widget even with the pointer elsewhere.
            if event.widget.winfo_toplevel()!=root:return
            selected=tabs.select()
            view=self.live_view if selected==str(live) else self.diag_view if selected==str(diag) else None
            if view is None:return
            widget=root.winfo_containing(root.winfo_pointerx(),root.winfo_pointery())
            if widget is None or widget.winfo_toplevel()!=root:return
            while widget is not None:
                if widget in (view.canvas,view.scroll):return view.wheel(event)
                widget=getattr(widget,'master',None)
        for event in ('<MouseWheel>','<Button-4>','<Button-5>'):
            root.bind(event,scroll_view,add='+')
        self.vars={}; top=ttk.Frame(live_content);top.pack(fill='x');
        for j,(key,label,unit,digits) in enumerate([('btc_hashrate','Bitcoin',' TH/s',2),('ltc_hashrate','Litecoin',' GH/s',3),('power_w','Reported power',' W',1),('vrm_reported_c','Reported VRM',' °C',1)]):
            top.columnconfigure(j,weight=1); f=tk.Frame(top,bg=PANEL,padx=12,pady=9,highlightbackground=BORDER,highlightthickness=1);f.grid(row=0,column=j,sticky='nsew',padx=3);tk.Label(f,text=label,bg=PANEL,fg=MUTED,font=('Segoe UI',11)).pack(anchor='w');v=tk.StringVar(value='—');self.vars[key]=(v,unit,digits);tk.Label(f,textvariable=v,bg=PANEL,fg={'btc_hashrate':BTC_COLOR,'ltc_hashrate':LTC_COLOR,'power_w':TEAL,'vrm_reported_c':ACC}[key],font=('Segoe UI',23,'bold')).pack(anchor='w')
        mid=ttk.Frame(live_content);mid.pack(fill='both',expand=True,pady=8)
        for j,(a,title) in enumerate([('btc','BTC • SHA-256'),('ltc','LTC • Scrypt')]):
            mid.columnconfigure(j,weight=1);f=ttk.LabelFrame(mid,text=title,padding=8,style='Card.TLabelframe');f.grid(row=0,column=j,sticky='nsew',padx=3)
            for k,l,u,d in [('chain_id','API chain ID','',0),('temp_c','Board temperature',' °C',1),('vrm_c','VRM temperature',' °C',1),('power_w','Board power',' W',1),('voltage_v','Board voltage',' V',3),('efficiency','Efficiency',' J/TH' if a=='btc' else ' J/GH',1),('frequency_mhz','Frequency',' MHz',0),('chips','ASIC count','',0),('mode','Operating mode','',0),('hw_pct','HW error rate','%',2),('accepted','Accepted shares','',0),('rejected','Rejected shares','',0),('best_diff','Miner best share','',0),('session_diff','Session best share','',0)]: self.field(f,a+'_'+k,l,u,d)
        f=ttk.LabelFrame(mid,text='Cooling & device',padding=8,style='Card.TLabelframe');f.grid(row=1,column=0,columnspan=2,sticky='ew',padx=3,pady=6); left=ttk.Frame(f,style='Card.TFrame');right=ttk.Frame(f,style='Card.TFrame');left.pack(side='left',fill='both',expand=True,padx=5);right.pack(side='left',fill='both',expand=True,padx=5)
        for k,l,u,d in [('fan_mode','Fan mode','',0),('target_0_c','API target 0',' °C',1),('target_1_c','API target 1',' °C',1),('fan1_pct','Fan 1 duty','%',0),('fan1_rpm','Fan 1 speed',' RPM',0),('fan2_pct','Fan 2 duty','%',0),('fan2_rpm','Fan 2 speed',' RPM',0)]:self.field(left,k,l,u,d)
        for k,l,u,d in [('input_v','Input voltage',' V',2),('wifi_dbm','Wi-Fi RSSI',' dBm',0),('uptime_s','Uptime',' s',0),('accepted','Accepted shares','',0),('rejected','Rejected shares','',0),('firmware','Firmware','',0),('power_error','Power fault','',0)]:self.field(right,k,l,u,d)
        self.active_pool_summary=tk.StringVar(value='Active pools: —')
        ttk.Label(live_content,textvariable=self.active_pool_summary,foreground=MUTED,wraplength=850,justify='left').pack(anchor='w',padx=4,pady=(0,4))
        self.share_summary=tk.StringVar(value='Recorded best shares: —')
        ttk.Label(live_content,textvariable=self.share_summary,foreground=ACC,wraplength=950,justify='left').pack(anchor='w',padx=4,pady=(0,4))
        # Compact additional live telemetry in a dedicated scrollable tab.
        dc=self.diag_view.content
        dh=ttk.Frame(dc);dh.pack(fill='x',pady=(0,5));ttk.Label(dh,text='Active pools and hardware diagnostics • read only',foreground=ACC,font=('Segoe UI',12,'bold')).pack(side='left');ttk.Button(dh,text='Export pool CSV',command=self.save_pool_csv).pack(side='right')
        self.pool_summary=tk.StringVar(value='Pool details unavailable')
        self.pool_summary_label=ttk.Label(dc,textvariable=self.pool_summary,justify='left',wraplength=850,foreground=MUTED);self.pool_summary_label.pack(fill='x',pady=(0,5))
        self.pool_summary_label.bind('<Configure>',lambda e:self.pool_summary_label.configure(wraplength=max(100,e.width-8)))
        columns=ttk.Frame(dc);columns.pack(fill='x');columns.columnconfigure(0,weight=1);columns.columnconfigure(1,weight=1)
        for j,a in enumerate(('btc','ltc')):
            panel=ttk.LabelFrame(columns,text='BTC • SHA-256' if a=='btc' else 'LTC board • Scrypt',style='Card.TLabelframe',padding=8);panel.grid(row=0,column=j,sticky='nsew',padx=3)
            for k,l,u,d in extra.POOL+extra.BOARD:
                if k=='pool_hosts' or (k=='reg_eff_ths' and a=='ltc'):continue
                if k=='pool_hashrate':u=' TH/s' if a=='btc' else ' GH/s'
                self.field(panel,a+'_'+k,l,u,d)
        panel=ttk.LabelFrame(dc,text='Device diagnostics & reported tuning limits',style='Card.TLabelframe',padding=8);panel.pack(fill='x',pady=5)
        for k,l,u,d in extra.DEVICE:self.field(panel,k,l,u,d)
        self.field(panel,'log_stamp','Latest current / ASIC log time','',0)
        self.field(panel,'startup_state','Startup / initialization','',0)
        self.grace_summary=tk.StringVar(value='Startup HW alert grace: —')
        ttk.Label(panel,textvariable=self.grace_summary,foreground=MUTED).pack(anchor='w')
        self.field(panel,'log_archive_status','Firmware log archive','',0)
        life=ttk.LabelFrame(dc,text='Board state & distinct hardware error counters',style='Card.TLabelframe',padding=8);life.pack(fill='x',pady=5)
        for a in ('btc','ltc'):
            for k,l,u,d in [('init_state','Initialization','',0),('power_state','Observed rail state','',0),('ready','Ready flag','',0),('paused','Paused flag','',0),('isolated','Isolated flag','',0),('valid','Valid flag','',0),('hw_errors','Global algorithm HW errors','',0),('nonces','Global algorithm nonces','',0),('register_hw_1m','Register errors (1m, reporting chips)','',0),('register_hw_rate_1m','Register error rate (1m, reporting chips)','%',2),('register_chip_count','Register reporting chips','',0)]:
                if a=='ltc' and k.startswith('register_'):continue
                self.field(life,a+'_'+k,a.upper()+' '+l,u,d)
        # Existing dashboard variables for global counters are retained where unique.
        ttk.Label(life,text='Rail state is inferred from measured voltage/power, not a confirmed switch command. Register, nonce, pool and communication counters are distinct.',foreground=MUTED,wraplength=850).pack(anchor='w')
        ttk.Button(dc,text='Open firmware logs & events',command=self.firmware_window).pack(anchor='w',pady=4)
        ttk.Label(dc,text='Log readings require a recent miner timestamp matching the PC clock. W/V current is estimated.\nTuning limits are not verified emergency shutdown temperatures. Pool share difficulty is not network difficulty.',foreground=MUTED,justify='left').pack(anchor='w',pady=5)
        toolbar=ttk.Frame(hist);toolbar.pack(fill='x');ttk.Label(toolbar,text='Period').pack(side='left');ttk.Combobox(toolbar,textvariable=self.range,values=['15 minutes','1 hour','6 hours','24 hours','7 days'],state='readonly',width=12).pack(side='left',padx=5);ttk.Combobox(toolbar,textvariable=self.graph,values=list(GRAPH_SERIES),state='readonly',width=26).pack(side='left');ttk.Button(toolbar,text='Refresh',command=self.refresh).pack(side='left',padx=5);ttk.Button(toolbar,text='Export CSV',command=lambda:self.save_csv(False)).pack(side='right'); 
        self.canvas=tk.Canvas(hist,bg=GRAPH_BG,highlightbackground=BORDER,highlightthickness=1,height=205);self.canvas.pack(fill='both',expand=True,pady=(6,2))
        rates=ttk.Frame(hist);rates.pack(fill='both',expand=True,pady=(2,5));rates.columnconfigure(0,weight=1);rates.columnconfigure(1,weight=1);rates.rowconfigure(0,weight=1)
        self.btc_canvas=tk.Canvas(rates,bg=GRAPH_BG,highlightbackground=BORDER,highlightthickness=1,height=125);self.btc_canvas.grid(row=0,column=0,sticky='nsew',padx=(0,3))
        self.ltc_canvas=tk.Canvas(rates,bg=GRAPH_BG,highlightbackground=BORDER,highlightthickness=1,height=125);self.ltc_canvas.grid(row=0,column=1,sticky='nsew',padx=(3,0))
        for c in (self.canvas,self.btc_canvas,self.ltc_canvas):
            c.bind('<Configure>',lambda e:self.draw());c.bind('<Motion>',self.chart_motion);c.bind('<Leave>',self.chart_leave);c.bind('<Button-1>',self.legend_click)
        ttk.Label(hist,text='Amber shading: observed startup / warm-up (first 180 s); amber line: detected restart.',foreground=MUTED).pack(anchor='w')
        self.hover_text=tk.StringVar(value='Hover over any chart for synchronized values. Click a legend to hide/show its line.')
        self.hover_label=tk.Label(hist,textvariable=self.hover_text,bg=BG,fg=MUTED,anchor='nw',justify='left',height=3,wraplength=1000);self.hover_label.pack(fill='x',pady=(0,4));self.hover_label.bind('<Configure>',lambda e:self.hover_label.configure(wraplength=max(100,e.width-8)))
        tabs.bind('<<NotebookTabChanged>>',lambda e:self.chart_leave());self.range.trace_add('write',lambda *a:self.refresh());self.graph.trace_add('write',lambda *a:self.graph_changed())
        cols=('time','target_0_c','target_1_c','btc_vrm_c','ltc_vrm_c','fan1_pct','fan2_pct','power_w','btc_hashrate','ltc_hashrate','note')
        self.history_table=ChipTable(hist,cols,'history',self.prefs,self.column_widths);self.tree=self.history_table.tree;self.tree.configure(height=6)
        self.history_table.frame.pack_configure(fill='x',expand=False,pady=(2,0))
        self.standard_cols=cols
        self.standard_labels=dict(zip(cols,['Local time','Target 0','Target 1','BTC VRM','LTC VRM','Fan 1 %','Fan 2 %','W','BTC TH/s','LTC GH/s','Note']))
        self.history_labels=self.standard_labels.copy()
        for k,l in self.history_labels.items():self.tree.heading(k,text=l,command=lambda k=k:self.sort_click(k));self.tree.column(k,width=170 if k=='time' else 94 if k!='note' else 180,minwidth=45,anchor='w')
        self.history_table.appearance.apply_columns();self.table_note=tk.StringVar();ttk.Label(hist,textvariable=self.table_note,foreground=MUTED).pack(anchor='w',before=self.history_table.frame)
        ct=ttk.Frame(chip);ct.pack(fill='x');ttk.Label(ct,text='Chip health • — = unavailable',foreground=MUTED).pack(side='left');ttk.Button(ct,text='Export chip CSV',command=lambda:self.save_csv(True)).pack(side='right'); cc=['algorithm','chain_id','chip_id','temperature_c','frequency_mhz','hw_errors','hw_rate_1m','estimated_hashrate_mhs']; self.chip_table=ChipTable(chip,cc,'chips',self.prefs,self.column_widths);self.chip_tree=self.chip_table.tree
        self.chip_labels={'algorithm':'Algorithm','chain_id':'Chain','chip_id':'Chip','health':'Health','health_basis':'Basis','rate_status':'Peer rate','rate_ghs':'Chip hashrate','rate_kind':'Rate source','frequency_mhz':'MHz','board_set_mv':'Set mV','hw_since_boot_pct':'Boot HW %','hw_pct_1m':'1m HW %','hw_pct_5m':'5m HW %','hw_pct_60m':'60m HW %','temperature_c':'Temp °C'};self.chip_tree.configure(columns=tuple(self.chip_labels))
        self.chip_tree.tag_configure('Severe',foreground='#ff7777');self.chip_tree.tag_configure('High',foreground='#ff9a78');self.chip_tree.tag_configure('Elevated',foreground=WARN);self.chip_tree.tag_configure('Low rate',foreground=WARN);self.chip_basic_labels=self.chip_labels.copy();self.chip_detail_labels={'algorithm':'Algorithm','chain_id':'Chain','chip_id':'Chip','hardware_errors_reported':'Reported HW','tune_error_count':'Tune errors','hw_1m':'HW 1m','shares_1m':'Shares 1m','hw_rate_1m':'HW 1m %','verified_nonces':'Verified nonces','hw_rate':'HW %','rate_samples':'Rate samples','rate_window_seconds':'Window (s)','effective_hashrate_raw':'Effective rate (BTC)','voltage_v':'Measured V'}
        ttk.Label(chip,text='Health: recent error rate (2/10/25% diagnostic bands); low rate = <70% of comparable peer median. Not manufacturer limits.',foreground=MUTED,wraplength=900).pack(anchor='w',before=self.chip_table.frame)
        ttk.Button(ct,text='Toggle diagnostics',command=self.toggle_chip_details).pack(side='right',padx=5)
        for k,l in self.chip_labels.items():self.chip_tree.heading(k,text=l,command=lambda k=k:self.sort_chips_click(k));self.chip_tree.column(k,width=130 if k=='rate_ghs' else 100,anchor='center')
        self.chip_table.appearance.apply_columns();self.chip_table.appearance.refresh()
        ch=ttk.Frame(tabs,padding=10);tabs.add(ch,text='Chip history & tuning');self.chip_history=ChipHistory(self,ch,__import__(__name__))
        foot=ttk.Frame(root,padding=8);foot.pack(side='bottom',fill='x',before=tabs);ttk.Button(foot,text='Add experiment note',command=self.add_note).pack(side='left');ttk.Button(foot,text='Open data folder',command=self.open_folder).pack(side='left',padx=5);ttk.Button(foot,text='Settings',command=self.settings_window).pack(side='left',padx=5);ttk.Button(foot,text='Alerts',command=self.alerts_window).pack(side='left');ttk.Button(foot,text='Firmware logs',command=self.firmware_window).pack(side='left',padx=5);ttk.Label(foot,text='Logs while running • — = unavailable',foreground=MUTED).pack(side='right');root.protocol('WM_DELETE_WINDOW',self.close);root.bind('<Unmap>',self.on_minimize,add='+');self.fit_startup();self.tick_id=root.after(200,self.tick)
        if self.prefs.get('auto_connect') is True and self.last_success_host:
            self.auto_connect_id=root.after(300,self.connect_on_launch)
    def connect_on_launch(self):
        self.auto_connect_id=None
        if self.exiting or self.prefs.get('auto_connect') is not True or not self.last_success_host:return
        self.ip.set(self.last_success_host)
        self.connect()
    def cancel_auto_connect(self):
        if self.auto_connect_id is not None:
            self.root.after_cancel(self.auto_connect_id);self.auto_connect_id=None
    def fit_startup(self):
        root=self.root;view=self.live_view
        # Measure the real widgets using the current font/DPI, including the
        # dashboard, notebook, connection controls and persistent footer.
        root.update_idletasks()
        view.canvas.configure(width=max(1,view.content.winfo_reqwidth()),
                              height=max(1,view.content.winfo_reqheight()))
        root.update_idletasks()
        x,y,work_w,work_h=desktop_work_area(root)
        scale=max(1.,float(root.tk.call('tk','scaling'))/(96/72))
        w,h=startup_size(max(1120,root.winfo_reqwidth()+8),
                         root.winfo_reqheight()+12,work_w,work_h,scale)
        root.minsize(min(850,w),min(480,h))
        root.geometry(f'{w}x{h}+{max(0,x+(work_w-w)//2)}+{max(0,y+(work_h-h-round(48*scale))//2)}')
        root.deiconify();view.schedule()

    def field(self,f,k,l,u,d):
        i=sum(1 for parent,_,_,_,_ in self.field_rows if parent is f)%2
        r=ttk.Frame(f,style=f'Table{i}.TFrame');r.pack(fill='x')
        label=ttk.Label(r,text=l,style=f'Table{i}.TLabel');label.pack(side='left')
        v=tk.StringVar(value='—');self.vars[k]=(v,u,d)
        value=ttk.Label(r,textvariable=v,style=f'Table{i}Value.TLabel');value.pack(side='right')
        self.field_rows.append((f,r,label,value,k))
        def row_style(hover=False):
            index=2 if hover and self.prefs.get('table_hover') else i
            r.configure(style=f'Table{index}.TFrame');label.configure(style=f'Table{index}.TLabel');value.configure(style=f'Table{index}Value.TLabel')
        for widget in (r,label,value):
            widget.bind('<Enter>',lambda e:row_style(True),add='+');widget.bind('<Leave>',lambda e:row_style(False),add='+')

    def address_focus_in(self,event=None):
        if self.ip.get()==ADDRESS_PLACEHOLDER:self.ip.set('')
    def address_focus_out(self,event=None):
        if not self.ip.get().strip():self.ip.set(ADDRESS_PLACEHOLDER)
    def connection_button_state(self,state):
        # Only the current session's telemetry can confirm a connection.
        labels={'idle':'Connect','connecting':'Connecting…','online':'Connected','retry':'Reconnecting…'}
        self.connect_button.configure(text=labels[state],style='Connected.TButton' if state=='online' else 'Accent.TButton',state='normal' if state=='idle' else 'disabled')
    def connect(self):
        self.cancel_auto_connect()
        if self.thread and self.thread.is_alive():messagebox.showinfo('Monitor','Disconnect and allow the current request to finish first.');return
        try: host=base_url(self.ip.get());interval=int(self.interval.get());assert 3<=interval<=60
        except Exception as e:messagebox.showerror('Connection','Enter a valid IP and polling interval.');return
        while not self.note_queue.empty():
            try:self.note_queue.get_nowait()
            except queue.Empty:break
        self.host=host; self.session+=1; self.last=None; self.stop=threading.Event();self.alerted=False; self.active_alerts.clear(); self.status.set('Connecting…');self.connection_button_state('connecting');self.save_settings();self.refresh(); self.thread=threading.Thread(target=self.worker,args=(host,interval,self.token.get(),self.stop,self.session),daemon=True);self.thread.start()
    def worker(self,host,interval,token,stop,session):
        info={}; device={}; next_info=0; next_device=0; log_state=log_poll.LogPoll(); last_target=None; pending=[]; last_pools=None;chip_tracker=health.Tracker();last_tuning=None;restore_pending=True
        while not stop.is_set():
            start=time.monotonic();stamp=now();chips=[];fresh_logs=None
            while True:
                try:pending.append(self.note_queue.get_nowait())
                except queue.Empty:break
            try:
                m=fetch(host,ENDPOINTS[0],token); warnings=[]
                if start>=next_device:
                    try:device=fetch(host,ENDPOINTS[1],token)
                    except Exception:device={};warnings.append('device status unavailable')
                    next_device=start+max(10,interval)
                if start>=next_info:
                    try:info=fetch(host,ENDPOINTS[2],token)
                    except Exception:info={};warnings.append('device info unavailable')
                    next_info=start+60
                try:pools=fetch(host,POOL_ENDPOINT,token)
                except Exception:pools=None;warnings.append('pool status unavailable')
                uptime=num(first(m.get('uptimeSeconds'),m.get('uptime_seconds'),device.get('uptime_seconds'),device.get('uptimeSeconds'),device.get('uptime_s'),m.get('uptime_s')))
                fresh_logs=log_state.update(start,now(),interval,uptime,lambda:fetch(host,LOG_ENDPOINT,token))
                row,chips=normalize(m,device,info,host,stamp,pools,extra.parse_log(log_state.diagnostics_data(),stamp));row.update(log_state.fields())
                # Log retry details stay in dedicated log fields, not the connection banner.
                row['error']='; '.join(warnings) or None
                target=(row['target_0_c'],row['target_1_c'],row['fan_mode']); notes=list(pending)
                if last_target is not None and target!=last_target:notes.append(f'Cooling config changed: {last_target} → {target}')
                if row.get('pool_status')=='Available':
                    current_pools=tuple(row.get(a+'_pool_hosts') for a in ('btc','ltc'))
                    if last_pools is not None and current_pools!=last_pools:notes.append(f'Active pools changed: {last_pools} → {current_pools}')
                    last_pools=current_pools
                row['chip_poll_interval_s']=interval
                row['chip_tracker_restart']=restore_pending
                if restore_pending:
                    restore_pending=False
                    try:
                        db=database()
                        try:chip_tracker.restore(db,row,interval)
                        finally:db.close()
                    except Exception:
                        chip_tracker.reset();warnings.append('chip rolling history restore unavailable');row['error']='; '.join(warnings)
                    chip_tracker.update(row,chips,interval,resume=True)
                else:chip_tracker.update(row,chips,interval)
                tuning=health.tuning_signature(row,chips)
                if last_tuning is not None:
                    changed=health.changes(last_tuning,tuning)
                    if changed:notes.append('Tuning change observed: '+'; '.join(changed))
                last_tuning=tuning
                row['note']=' | '.join(notes) or None; last_target=target
            except Exception as e:row=dict.fromkeys(FIELDS);row.update(time=stamp,host=host,status='offline',error=str(e)[:250]);chips=[];chip_tracker.reset();restore_pending=False
            if stop.is_set():break
            telemetry_online=row['status']=='online'
            try:record(row,chips,firmware_data=fresh_logs,track_firmware=True); pending=[] if row['status']=='online' else pending
            except Exception as e:row['error']='Logging failed: '+str(e)[:200];row['status']='log error'
            # A local database error is not a miner connection failure.
            row['telemetry_online']=telemetry_online
            self.q.put((session,row,chips));stop.wait(max(0,interval-(time.monotonic()-start)))
    def disconnect(self):
        self.cancel_auto_connect()
        if self.stop:self.stop.set()
        self.session+=1;self.status.set('Disconnected');self.connection_button_state('idle');self.last=None
        for v,u,d in self.vars.values():v.set('—')
        self.latest_chips=[];self.chip_table.update([]);self.pool_summary.set('Pool details unavailable');self.active_pool_summary.set('Active pools: —')
    def share_value(self,value):
        return format_difficulty(value,self.prefs.get('share_display')==SHARE_DISPLAY_OPTIONS[1])
    def field_value(self,key,value,unit='',digits=1):
        if key in SHARE_FIELDS:return self.share_value(value)
        if key=='log_stamp' and value:return display_time(value,self.prefs['clock'],date=True)
        if key=='uptime_s':return display_uptime(value,self.prefs['uptime'])
        if key.endswith('_c') or key=='temperature_c':return fmt(display_temp(value,self.prefs['temp']),' °'+self.prefs['temp'],digits)
        return fmt(value,unit,digits)
    def render_live(self):
        self.grace_summary.set('Startup HW alert grace: active (chip alerts only)' if self.last and fw.grace_active(self.last,self.prefs.get('startup_grace_s',180)) else 'Startup HW alert grace: inactive')
        if self.last:
            for k,(v,u,d) in self.vars.items():v.set(self.field_value(k,self.last.get(k),u,d))
        for _,_,_,value,k in self.field_rows:
            limit=self.limits.get('vrm');reading=num(self.last.get(k)) if self.last else None
            value.configure(foreground=WARN if self.prefs.get('table_diagnostics') and k=='vrm_reported_c' and limit is not None and reading is not None and reading>=limit else FG)
        self.active_pool_summary.set('Active pools:  '+ '  |  '.join(label+': '+str(self.last.get(a+'_pool_hosts') or '—') for a,label in [('btc','BTC'),('ltc','Scrypt')]) if self.last else 'Active pools: —')
        details=json.loads(self.last.get('pool_details') or '[]') if self.last else []
        if details:
            lines=[]
            for p in details:
                alg='BTC' if p['algo']==0 else 'Scrypt';endpoint=f"{p['host']}:{p['port']}" if p['host'] else '—'
                status='disabled' if not p['enabled'] else 'connected' if p['state']==4 else 'state '+str(p['state'])
                lines.append(f"{alg} • {endpoint} • {status}"+(' • backup' if p['using_backup'] else '')+f" • {p['role']} • weight {p['weight']}% • diff {fmt(p['difficulty'],digits=0)} • accepted {fmt(p['accepted'],digits=0)} • rejected {fmt(p['rejected'],digits=0)} • latency {fmt(p['submit_latency_ms'],' ms',0)}")
            self.pool_summary.set('\n'.join(lines))
        else:self.pool_summary.set('No configured pools reported' if self.last and self.last.get('pool_status')=='Available' else 'Pool details unavailable')
        for k,label in self.chip_labels.items():
            if k=='temperature_c':label='Temp °'+self.prefs['temp']
            if k==self.chip_sort_key:label+=' ↓' if self.chip_sort_desc else ' ↑'
            self.chip_tree.heading(k,text=label)
        chips=[dict(c,temperature_c=display_temp(c.get('temperature_c'),self.prefs['temp'])) for c in self.latest_chips]
        self.chip_table.update(self.sorted_chips(chips))
    def toggle_chip_details(self):
        self.chip_labels=(self.chip_detail_labels if self.chip_labels==self.chip_basic_labels else self.chip_basic_labels).copy()
        self.chip_sort_key=None;self.chip_sort_desc=False;self.chip_tree.configure(columns=tuple(self.chip_labels))
        for k,l in self.chip_labels.items():self.chip_tree.heading(k,text=l,command=lambda k=k:self.sort_chips_click(k));self.chip_tree.column(k,width=130 if k in ('rate_ghs','effective_hashrate_raw') else 94,minwidth=45,anchor='center')
        self.chip_table.appearance.apply_columns();self.render_live()
    def sorted_chips(self,chips):
        key=self.chip_sort_key
        if not key:return chips
        valid=[c for c in chips if c.get(key) is not None];missing=[c for c in chips if c.get(key) is None]
        return sorted(valid,key=lambda c:str(c[key]).casefold() if key in ('algorithm','health','health_basis','rate_status','rate_kind') else (num(c[key]) if num(c[key]) is not None else float('inf')),reverse=self.chip_sort_desc)+missing
    def sort_chips_click(self,key):
        if self.chip_sort_key!=key:self.chip_sort_key=key;self.chip_sort_desc=False
        elif not self.chip_sort_desc:self.chip_sort_desc=True
        else:self.chip_sort_key=None;self.chip_sort_desc=False
        self.render_live()
    def tick(self):
        while True:
            try:action,arg=self.tray.events.get_nowait()
            except queue.Empty:break
            if action=='exit':self.exit();return
            if action in ('show','settings','alerts'):
                self.restore()
                if action=='settings':self.settings_window()
                if action=='alerts':self.alerts_window()
            elif action=='error' and self.hidden:self.restore()
        newest=None
        while True:
            try:
                session,row,chips=self.q.get_nowait()
                if session==self.session:
                    if row.get('status')=='online' and row.get('host')==self.host and self.last_success_host!=self.host:
                        self.last_success_host=self.host;self.save_settings()
                    newest=(row,chips);self.check_alerts(row,chips)
            except queue.Empty:break
        if newest:
            row,chips=newest;self.last=row;self.latest_chips=chips;self.status.set(('Online' if row['status']=='online' else row['status'].upper())+' • '+display_time(row['time'],self.prefs['clock'])+(' • '+row['error'][:65] if row.get('error') else ''))
            self.connection_button_state('online' if row.get('telemetry_online',row['status']=='online') else 'retry')
            self.render_live();self.refresh();self.chip_history.maybe_refresh()
            if getattr(self,'firmware_view',None) and self.firmware_view.w.winfo_exists():self.firmware_view.refresh()
        if self.hidden and not self.tray.ok:self.restore()
        if not self.exiting:self.tick_id=self.root.after(250,self.tick)
    def refresh(self):
        if not self.host:
            try:self.host=base_url(self.ip.get())
            except Exception:return
        try:self.rows=history(self.host,{'15 minutes':.25,'1 hour':1,'6 hours':6,'24 hours':24,'7 days':168}[self.range.get()])
        except Exception:return
        self.refresh_share_summary();self.update_history_table();self.draw()
    def refresh_share_summary(self):
        if not self.host:return
        try:
            best=self.share_tracker.update(self.host)
            self.share_summary.set('Recorded best shares (first observed): '+ '   |   '.join(a.upper()+': '+self.share_value(best[a][0])+' @ '+display_time(best[a][1],self.prefs['clock'],date=True) if a in best else a.upper()+': —' for a in ('btc','ltc')))
        except (OSError,sqlite3.Error,ValueError):self.share_summary.set('Recorded best shares unavailable')
    def graph_changed(self):
        if not hasattr(self,'tree'):return
        shares=self.graph.get() in ('BTC best shares','LTC best shares')
        labels={'time':'Local time','btc_best_diff':'BTC miner best','btc_session_diff':'BTC session best','ltc_best_diff':'LTC miner best','ltc_session_diff':'LTC session best','note':'Note'} if shares else self.standard_labels
        if self.graph.get() in extra.GRAPHS:
            labels={'time':'Local time',**dict(GRAPH_SERIES[self.graph.get()]),'note':'Note'}
            if self.graph.get().startswith('Pool') or 'pool hashrate' in self.graph.get():labels.update(btc_pool_hosts='BTC active pools',ltc_pool_hosts='Scrypt active pools')
            if self.graph.get().startswith('Log') or self.graph.get()=='Core current (A)':labels['log_stamp']='Miner log time'
        if list(self.history_labels)!=list(labels):
            self.history_labels=labels.copy();self.sort_key=None;self.sort_desc=False
            self.tree.configure(columns=tuple(labels))
            for k,l in labels.items():
                self.tree.heading(k,text=l,command=lambda k=k:self.sort_click(k));self.tree.column(k,width=170 if k=='time' or k in SHARE_FIELDS else 220 if k in extra.TEXT_FIELDS or k=='note' else 94,minwidth=45,anchor='w')
            self.history_table.appearance.apply_columns();self.update_history_table(reset=True)
        self.draw()
    def sort_click(self,key):
        if self.sort_key!=key:self.sort_key=key;self.sort_desc=False
        elif not self.sort_desc:self.sort_desc=True
        else:self.sort_key=None;self.sort_desc=False
        self.update_history_table(reset=True)
    def update_history_table(self,reset=False):
        tree=self.tree;old=list(tree.get_children());fraction=tree.yview()[0];top=old[min(len(old)-1,int(fraction*len(old)))] if old else None
        # Bound the GUI table, not the database, charts or CSV export.
        rows=sort_history(self.rows[-2000:],self.sort_key,self.sort_desc);wanted=[];existing=set(old);counts={}
        for r in rows:
            key=r['time'];n=counts.get(key,0);counts[key]=n+1;iid=key+'#'+str(n);wanted.append(iid)
            mode=self.graph.get(); graph_digits=GRAPH_FORMAT.get(mode,('',1))[1]; graph_keys=dict(GRAPH_SERIES.get(mode,[]))
            vals=[display_time(r['time'],self.prefs['clock'],date=True) if k=='time' else self.field_value(k,r.get(k),digits=3 if k=='ltc_hashrate' else 2 if k=='btc_hashrate' else graph_digits if k in graph_keys else 1) for k in tree['columns']]
            if iid in existing:
                if tuple(map(str,tree.item(iid,'values')))!=tuple(map(str,vals)):tree.item(iid,values=vals)
            else:tree.insert('','end',iid=iid,values=vals)
        removed=existing-set(wanted)
        if removed:tree.delete(*removed)
        if list(tree.get_children())!=wanted:
            for j,iid in enumerate(wanted):tree.move(iid,'',j)
        if reset or fraction<1e-9:tree.yview_moveto(0)
        elif top in wanted:tree.yview_moveto(wanted.index(top)/len(wanted))
        for k,l in self.history_labels.items():
            if k.endswith('_c'):l+=' °'+self.prefs['temp']
            elif k in dict(GRAPH_SERIES.get(self.graph.get(),[])) and self.graph.get() in extra.GRAPHS:l+=GRAPH_FORMAT[self.graph.get()][0]
            tree.heading(k,text=l+(' ↓' if self.sort_desc else ' ↑' if self.sort_key==k else '') if self.sort_key==k else l)
        self.table_note.set(f'{len(rows):,} of {len(self.rows):,} samples shown (latest 2,000 max); charts and CSV retain full available history.')
        self.history_table.appearance.restripe();self.history_table.schedule()
    def graph_value(self,row,key):
        if key in SHARE_FIELDS:
            v=difficulty(row.get(key)) if row.get('status')=='online' else None
            return num(v) if v is not None else None
        v=chart_value(row,key)
        return display_temp(v,self.prefs['temp']) if key.endswith('_c') else v
    def draw(self):
        self.chart_states={};self.legend_bounds={};rows=sorted(self.rows,key=lambda r:datetime.fromisoformat(r['time']).timestamp())
        times=[datetime.fromisoformat(r['time']).timestamp() for r in rows]
        self.chart_left=67
        if self.graph.get().endswith('best shares') and self.prefs.get('share_display')!=SHARE_DISPLAY_OPTIONS[1]:
            from tkinter import font as tkfont
            values=[self.graph_value(r,k) for r in rows for k,_ in GRAPH_SERIES[self.graph.get()]]
            values=[v for v in values if v is not None]
            if values:
                upper=max(values)+max((max(values)-min(values))*.08,.2)
                self.chart_left=max(67,tkfont.nametofont('TkDefaultFont').measure(self.share_value(round(upper)))+14)
        for c,mode in ((self.canvas,self.graph.get()),(self.btc_canvas,'BTC hashrate'),(self.ltc_canvas,'LTC hashrate')):self.draw_panel(c,mode,rows,times)
        if self.hover_canvas in self.chart_states and self.hover_pos is not None:self.show_chart_hover(*self.hover_pos)
    def draw_panel(self,c,mode,rows,times):
        c.delete('all');w=c.winfo_width();h=c.winfo_height()
        if w<100 or h<80:return
        series=GRAPH_SERIES[mode];unit,digits=GRAPH_FORMAT[mode]
        if mode in ('Temperatures','Thermal tuning limits'):unit=' °'+self.prefs['temp']
        hidden=self.hidden_series.get(c,set())
        entries=[((mode+' ('+unit.strip()+')' if unit.strip() else mode) if len(series)==1 else label, GRAPH_PALETTES[mode][j],(mode,key) not in hidden) for j,(key,label) in enumerate(series)]
        y0,bounds=draw_legend(c,entries,w,muted=MUTED)
        self.legend_bounds[c]=(mode,series,bounds)
        vals=[self.graph_value(r,k) for k,l in series for r in rows];vals=[v for v in vals if v is not None]
        if not vals or y0+20>=h-27:c.create_text(w/2,max(y0+6,h/2),text=mode+' • '+('No available samples' if not vals else 'Enlarge chart to view samples'),fill=MUTED);return
        lo=min(vals);hi=max(vals);pad=max((hi-lo)*.08,.002 if mode=='LTC hashrate' else .05 if mode=='BTC hashrate' else .2);lo-=pad;hi+=pad
        if mode.endswith('best shares'):lo=max(0,lo)
        x0=min(getattr(self,'chart_left',67),w-45);x1=w-18;y1=h-27;span=max(times[-1]-times[0],1)
        X=lambda t:x0+(t-times[0])/span*(x1-x0)
        Y=lambda v:y1-(v-lo)/(hi-lo)*(y1-y0)
        self.chart_states[c]=(rows,times,series,x0,x1,y0,y1,span,X,Y,mode,unit,digits)
        for j in range(4):
            v=lo+(hi-lo)*j/3;y=Y(v);c.create_line(x0,y,x1,y,fill=GRID);c.create_text(x0-6,y,text=self.share_value(v if self.prefs.get('share_display')==SHARE_DISPLAY_OPTIONS[1] else round(v)) if mode.endswith('best shares') else f'{v:.{digits}f}',anchor='e',fill=MUTED)
        fw.mark_chart(c,rows,times,X,y0,y1)
        # Solid strokes, drawn widest first: exact overlaps retain a visible
        # colored outer edge without moving any measurement off its true value.
        widths={'Temperatures':(4,3,2,2,2,1), 'Power':(3,3,1.5)}.get(mode,tuple(3 if j<2 else 1.5 for j in range(len(series))) if len(series)>1 else (2,))
        step=max(1,math.ceil(len(rows)/1200));indices=list(range(0,len(rows),step))
        if indices[-1]!=len(rows)-1:indices.append(len(rows)-1)
        for j,(key,label) in enumerate(series):
            color=GRAPH_PALETTES[mode][j]
            if (mode,key) in hidden:continue
            segment=[]
            def flush():
                if len(segment)>1:c.create_line(*[z for pt in segment for z in pt],fill=color,width=widths[j],capstyle='round',joinstyle='round',tags=('trace','trace_'+key))
                elif segment:
                    x,y=segment[0];c.create_oval(x-2,y-2,x+2,y+2,fill=color,outline='',tags=('trace','trace_'+key))
            # Check skipped samples for missing values as well: never connect
            # across an explicitly missing/offline measurement.
            prev=-1
            for idx in indices:
                if step>1 and any(self.graph_value(rows[i],key) is None for i in range(prev+1,idx)):
                    flush();segment=[]
                v=self.graph_value(rows[idx],key)
                if v is None:flush();segment=[]
                else:
                    if mode.endswith('best shares') and segment:segment.append((X(times[idx]),segment[-1][1]))
                    segment.append((X(times[idx]),Y(v)))
                prev=idx
            flush()
        for j in range(5 if w>600 else 3):
            count=4 if w>600 else 2;t=times[0]+(times[-1]-times[0])*j/count
            if times[-1]==times[0] and j:break
            c.create_text(X(t),h-12,text=display_time(t,self.prefs['clock'],False),anchor='w' if j==0 else 'e' if j==count else 'center',fill=MUTED,font=('Segoe UI',9))
    def toggle_series(self,c,mode,key):
        hidden=self.hidden_series.setdefault(c,set());item=(mode,key)
        if item in hidden:hidden.remove(item)
        else:hidden.add(item)
        c.configure(cursor='');self.draw()
    def legend_hit(self,c,x=None,y=None):
        state=self.legend_bounds.get(c)
        if not state:return None
        mode,series,bounds=state
        if x is not None and y is not None:j=legend_index(bounds,x,y)
        else:j=next((int(tag[7:]) for tag in c.gettags('current') if tag.startswith('legend_')),None)
        return (mode,series[j][0]) if j is not None else None
    def legend_click(self,event):
        hit=self.legend_hit(event.widget,event.x,event.y)
        if hit:self.toggle_series(event.widget,*hit)
    def chart_motion(self,event):
        event.widget.configure(cursor='hand2' if self.legend_hit(event.widget,event.x,event.y) else '')
        self.hover_canvas=event.widget;self.hover_pos=(event.x,event.y);self.show_chart_hover(event.x,event.y)
    def chart_leave(self,event=None):
        self.hover_pos=None;self.hover_canvas=None
        for c in (self.canvas,self.btc_canvas,self.ltc_canvas):c.delete('hover');c.configure(cursor='')
        self.hover_text.set('Hover over any chart for synchronized values. Click a legend to hide/show its line.')
    def show_chart_hover(self,mx,my):
        for c in (self.canvas,self.btc_canvas,self.ltc_canvas):c.delete('hover')
        st=self.chart_states.get(self.hover_canvas)
        if not st:return
        rows,times,series,x0,x1,y0,y1,span,X,Y,mode,unit,digits=st
        if not x0<=mx<=x1 or not y0<=my<=y1:
            self.hover_text.set('Hover over any chart for synchronized values. Click a legend to hide/show its line.');return
        idx=nearest_sample(times,times[0]+(mx-x0)/(x1-x0)*span);r=rows[idx];t=times[idx];parts=[];seen=set()
        for c,state in self.chart_states.items():
            rr,tt,ss,a,b,ylo,yhi,sp,xx,yy,md,u,d=state;x=xx(t);c.create_line(x,ylo,x,yhi,fill=MUTED,dash=(4,3),tags='hover')
            for j,(key,label) in enumerate(ss):
                v=self.graph_value(r,key);color=GRAPH_PALETTES[md][j]
                if v is not None and (md,key) not in self.hidden_series.get(c,set()):
                    y=yy(v);radius=5+j%3;c.create_oval(x-radius,y-radius,x+radius,y+radius,outline=color,width=2,tags='hover')
                if key not in seen:parts.append((md if len(ss)==1 else label,self.share_value(r.get(key)) if key in SHARE_FIELDS and v is not None else fmt(v,u,d),color));seen.add(key)
        header=display_time(r['time'],self.prefs['clock'],date=True)
        if r.get('miner_restart'):header+=' • restart detected'
        elif r.get('startup_state')=='Startup / warm-up':header+=' • startup / warm-up'
        self.hover_text.set(header+'  |  '+'   ·   '.join(label+': '+value for label,value,color in parts))
        c=self.hover_canvas;w=c.winfo_width();h=c.winfo_height()
        # Tooltip on hovered panel; shared readout below charts always shows all values.
        from tkinter import font as tkfont
        font=tkfont.nametofont('TkDefaultFont');line=font.metrics('linespace')+3
        local=[(label,self.share_value(r.get(k)) if k in SHARE_FIELDS and self.graph_value(r,k) is not None else fmt(self.graph_value(r,k),unit,digits),GRAPH_PALETTES[mode][j]) for j,(k,label) in enumerate(series)]
        tw=max(font.measure(header),max(font.measure(l+'  '+v) for l,v,_ in local))+22;th=(len(local)+1)*line+10
        if th>h-8:return
        x=X(t);tx=max(4,min(x+9 if x+9+tw<w else x-tw-9,w-tw-4));ty=max(4,min(my+8,h-th-4))
        c.create_rectangle(tx,ty,tx+tw,ty+th,fill=PANEL,outline=BORDER,tags='hover');c.create_text(tx+8,ty+line/2+4,text=header,anchor='w',fill=FG,tags='hover')
        for j,(label,v,col) in enumerate(local):
            y=ty+(j+1.5)*line+4;c.create_text(tx+8,y,text=label,anchor='w',fill=col,tags='hover');c.create_text(tx+tw-8,y,text=v,anchor='e',fill=FG,tags='hover')
    def save_pool_csv(self):
        if not self.host:return messagebox.showinfo('Export','Connect to a miner first.')
        path=filedialog.asksaveasfilename(defaultextension='.csv',initialfile='h15_pools.csv',filetypes=[('CSV','*.csv')])
        if path:
            try:export_pools(path,self.host);messagebox.showinfo('Export','Pool history exported.')
            except Exception as e:messagebox.showerror('Export',str(e))
    def save_csv(self,chip):
        if not self.host:return messagebox.showinfo('Export','Connect to a miner first.')
        path=filedialog.asksaveasfilename(defaultextension='.csv',initialfile='h15_chips.csv' if chip else 'h15_history.csv',filetypes=[('CSV','*.csv')]);
        if path:
            try:export(path,self.host,chip);messagebox.showinfo('Export','CSV exported.')
            except Exception as e:messagebox.showerror('Export',str(e))
    def add_note(self):
        if not self.thread or not self.thread.is_alive() or self.stop.is_set():return messagebox.showinfo('Note','Connect first.')
        n=simpledialog.askstring('Experiment note','Record a change or observation (e.g. 36°C targets; fans louder).');
        if n:self.note_queue.put(n)
    def open_folder(self):
        if os.name=='nt':os.startfile(ROOT)
        else:messagebox.showinfo('Data folder',str(ROOT))
    def dialog(self,key,title):
        old=self.dialogs.get(key)
        if old and old.winfo_exists():old.deiconify();old.lift();old.focus_set();return None
        w=tk.Toplevel(self.root);w.title(title);w.configure(bg=BG);window_drag.install(w);install_app_icon(w);install_native_caption(w);self.dialogs[key]=w;w.protocol('WM_DELETE_WINDOW',w.destroy);return w
    def firmware_window(self):
        w=self.dialog('firmware','Harlo H15 Monitor — Firmware logs & events')
        if w is not None:self.firmware_view=LogWindow(self,w,__import__(__name__))
    def settings_window(self,tab=None):
        from settings_ui import SettingsWindow
        w=self.dialog('settings','Harlo H15 Monitor — Settings')
        if w is None:
            if tab and getattr(self,'settings_view',None):self.settings_view.select(tab)
            return
        self.settings_view=SettingsWindow(self,w,__import__(__name__),tab)
    def apply_appearance(self):
        ta.style(self.root,self.prefs)
        for table in (self.history_table,self.chip_table,self.chip_history.table):
            table.appearance.refresh();table.appearance.apply_columns();table.schedule()
        if getattr(self,'firmware_view',None) and self.firmware_view.w.winfo_exists():self.firmware_view.apply_appearance()
        if getattr(self,'alerts_table',None) and self.alerts_table.tree.winfo_exists():self.alerts_table.appearance.refresh();self.alerts_table.appearance.apply_columns();self.alerts_table.schedule()
    def alerts_window(self):
        w=self.dialog('alerts','Harlo H15 Monitor — Alerts')
        if w is None:return
        f=ttk.Frame(w,padding=14);f.pack(fill='both',expand=True)
        ttk.Label(f,text='Triggered alerts • current session',foreground=ACC).pack(anchor='w')
        w.geometry('790x410');w.minsize(540,260)
        self.alert_log_var=tk.StringVar(value='\n'.join(self.alert_log[-100:]) or 'No alerts this session.')
        self.alerts_table=ChipTable(f,('time','message'),'alerts',self.prefs,self.column_widths)
        tree=self.alerts_table.tree;tree.heading('time',text='Local time');tree.heading('message',text='Alert message');tree.column('time',width=185);tree.column('message',width=540);self.alerts_table.appearance.apply_columns()
        self.render_alert_history()
        ttk.Button(f,text='Configure thresholds',command=lambda:self.settings_window('Alerts')).pack(side='left')
        ttk.Button(f,text='Close',command=w.destroy).pack(side='right')
    def render_alert_history(self):
        table=getattr(self,'alerts_table',None)
        if table is None or not table.tree.winfo_exists():return
        tree=table.tree;old=list(tree.get_children());fraction=tree.yview()[0];top=old[min(len(old)-1,int(fraction*len(old)))] if old else None;wanted=[];counts={}
        for entry in reversed(self.alert_log[-100:]):
            stamp,sep,msg=entry.partition(' • ');count=counts.get(entry,0);counts[entry]=count+1;iid=entry+'#'+str(count);wanted.append(iid)
            if not tree.exists(iid):tree.insert('','end',iid=iid,values=(stamp,msg),tags=('Elevated',))
        if not wanted:
            wanted=['empty']
            if not tree.exists('empty'):tree.insert('','end',iid='empty',values=('—','No alerts this session.'))
        removed=set(old)-set(wanted)
        if removed:tree.delete(*removed)
        if list(tree.get_children())!=wanted:
            for i,iid in enumerate(wanted):tree.move(iid,'',i)
        if fraction<1e-9:tree.yview_moveto(0)
        elif top in wanted:tree.yview_moveto(wanted.index(top)/len(wanted))
        table.appearance.restripe();table.schedule()
    def check_alerts(self,row,chips=()):
        if row.get('status')!='online':return
        hits=alert_hits(row,self.limits)
        if not fw.grace_active(row,self.prefs.get('startup_grace_s',180)):
            hits.update({str(k):(label,v,limit,'%') for k,(label,v,limit) in health.hits(chips,self.limits).items()})
        new=set(hits)-self.active_alerts;self.active_alerts=set(hits)
        if not new:return
        messages=[]
        for k in sorted(new):
            label,v,limit,unit=hits[k]
            if k=='vrm':v=display_temp(v,self.prefs['temp']);limit=display_temp(limit,self.prefs['temp']);unit='°'+self.prefs['temp']
            messages.append(f'{label}: {v:.2f} {unit} (threshold {limit:g})')
        stamp=display_time(row['time'],self.prefs['clock'],date=True);self.alert_log.extend(stamp+' • '+m for m in messages);self.alert_log=self.alert_log[-100:]
        try:
            with (ROOT/'alerts.log').open('a',encoding='utf-8') as log:log.write('\n'.join(stamp+' • '+m for m in messages)+'\n')
        except OSError:pass
        aw=self.dialogs.get('alerts')
        if aw and aw.winfo_exists():self.alert_log_var.set('\n'.join(self.alert_log[-100:]));self.render_alert_history()
        self.root.bell()
        # Nonmodal warning: never block telemetry processing or logging while in tray.
        w=tk.Toplevel(self.root);w.title('H15 monitoring alert');w.configure(bg=BG);window_drag.install(w);install_native_caption(w);install_app_icon(w)
        ttk.Label(w,text='\n'.join(messages)+'\n\nLocal warning only; no miner settings changed.',padding=16,wraplength=450).pack();ttk.Button(w,text='Dismiss',command=w.destroy).pack(pady=8);w.attributes('-topmost',True)
    def on_minimize(self,event):
        if event.widget==self.root and self.prefs['minimize_tray'] and not self.exiting:self.root.after_idle(self.try_hide_minimized)
    def try_hide_minimized(self):
        if self.root.state()=='iconic' and self.tray.ok:self.hide()
    def hide(self):
        if not self.tray.ok:return False
        self.save_settings();self.hidden=True;self.root.withdraw();return True
    def restore(self):
        self.hidden=False;self.root.deiconify();self.root.lift();self.root.focus_force()
    def save_settings(self):
        address=self.ip.get().strip()
        if saved_address(address)==ADDRESS_PLACEHOLDER:address=''
        try:SETTINGS.write_text(json.dumps({'host':address,'last_success_host':self.last_success_host,'interval':self.interval.get(),'alert':self.limits.get('vrm'),'preferences':self.prefs,'alerts':self.limits,'column_widths':self.column_widths},indent=2))
        except OSError:pass
    def close(self):
        if self.prefs['close_tray'] and self.hide():return
        self.exit()
    def exit(self):
        self.exiting=True;self.save_settings();self.tray.stop();self.disconnect()
        if self.tick_id is not None:self.root.after_cancel(self.tick_id)
        for view in (self.live_view,self.chip_table,self.history_table):
            if view.pending is not None:view.parent.after_cancel(view.pending) if hasattr(view,'parent') else view.frame.after_cancel(view.pending);view.pending=None
        self.root.destroy()

# Keep the lock alive until process teardown, including any final worker cleanup.
_process_instance_lock = None

def run():
    global _process_instance_lock
    if _process_instance_lock is not None:
        notify_already_running()
        return 0
    guard = InstanceLock(ROOT / 'monitor.instance.lock')
    if not guard.acquire():
        notify_already_running()
        return 0
    _process_instance_lock = guard
    initialize_process_identity()
    root = tk.Tk()
    App(root)
    root.mainloop()
    return 0

if __name__=='__main__':
    raise SystemExit(run())
