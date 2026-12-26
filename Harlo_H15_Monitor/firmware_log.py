"""Local, read-only firmware log archive and observed miner lifecycle diagnostics."""
import re, hashlib, json, math, csv
from datetime import datetime

FIELDS=['startup_state','miner_restart','log_archive_status']+[a+'_'+k for a in ('btc','ltc') for k in ('init_state','power_state','ready','paused','isolated','valid','register_hw_1m','register_hw_rate_1m','register_chip_count')]
STARTUP_COLOR='#61502c'; RESTART_COLOR='#e6ad65'

def number(v):
    return v if isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) and v>=0 else None

def grace_active(row,seconds):
    u=number(row.get('uptime_s'));s=number(seconds)
    return row.get('status')=='online' and u is not None and s is not None and u<s

def add_state(row,m):
    for a,alg in [('btc','sha256d'),('ltc','scrypt')]:
        boards=[b for b in m.get('chains') or [] if isinstance(b,dict) and b.get('algorithm')==alg]
        if len(boards)!=1:continue
        b=boards[0]
        for k in ('ready','paused','isolated','valid'):
            row[a+'_'+k]=b.get(k) if isinstance(b.get(k),bool) else None
        ready,paused,isolated,valid=(row[a+'_'+k] for k in ('ready','paused','isolated','valid'))
        row[a+'_init_state']='Isolated' if isolated is True else 'Paused' if paused is True else 'Online / ready' if ready is True and valid is not False else 'Not ready' if ready is False or valid is False else 'Unknown'
        # Voltage and power are observations, not a guarantee of rail command state.
        v=number(b.get('volt_mv'));p=number(b.get('power_w'))
        row[a+'_power_state']='Rail voltage present' if v is not None and v>500 else 'Low voltage / power observed' if v is not None and v<200 and p is not None and p<2 else 'Unknown'
    u=number(row.get('uptime_s'))
    # Mark the first 180 seconds as startup/warm-up, independent of alert preferences.
    # Later explicit not-ready flags are distinguished from the warm-up window.
    if u is not None and u<180:row['startup_state']='Startup / warm-up'
    elif any(row.get(a+'_ready') is False for a in ('btc','ltc')):row['startup_state']='Board not ready'
    elif all(row.get(a+'_ready') is True for a in ('btc','ltc')):row['startup_state']='Both boards ready'
    else:row['startup_state']='Unknown'
    # Native BTC register interval counts are separate from global nonce and pool counters.
    chips=[c for c in m.get('chips') or [] if isinstance(c,dict) and c.get('chain_id')==row.get('btc_chain_id') and row.get('btc_chain_id') is not None]
    errors=[number(c.get('hw_1m')) for c in chips];work=[number(c.get('shares_1m')) for c in chips]
    if chips and all(x is not None for x in errors):
        row['btc_register_hw_1m']=sum(errors);row['btc_register_chip_count']=len(chips)
    if chips and all(x is not None for x in errors+work) and sum(work)>0:
        # API hw_rate_1m = hw_1m / shares_1m, as demonstrated in supplied fixture.
        row['btc_register_hw_rate_1m']=100*sum(errors)/sum(work)

def init(db):
    db.executescript('''CREATE TABLE IF NOT EXISTS firmware_archive(id INTEGER PRIMARY KEY,host TEXT NOT NULL,observed TEXT NOT NULL,boot INTEGER NOT NULL,kind TEXT NOT NULL,line TEXT NOT NULL,digest TEXT NOT NULL, UNIQUE(host,digest));
    CREATE INDEX IF NOT EXISTS firmware_host ON firmware_archive(host,id);
    CREATE TABLE IF NOT EXISTS firmware_state(host TEXT PRIMARY KEY, boot INTEGER NOT NULL, payload TEXT NOT NULL);''')

def category(line):
    if 'M1_RECOVERY:' in line:return 'Recovery'
    if 'M1_VOLT_TRANSITION:' in line:return 'Voltage transition'
    if 'TPS546:' in line or 'Enabling VCORE' in line or 'Disabling VCORE' in line:return 'Power / voltage'
    if any(s in line for s in ('Initializing THOR system','Reset reason:', 'Custom restart reason:', 'BOARD_START:', 'System startup completed','Startup pre-cooling','LT0051_INIT:')):return 'Startup / boards'
    if re.search(r'(^|\]\s*)[WE]\s*\(',line):return 'Warning / error'
    if 'SYS_MON:' in line:return 'Telemetry'
    return 'Other'

def save(db,row,data):
    """Store unique observed log lines and API transitions, scoped to host and boot.
    Log timestamps are kept verbatim; observed time is PC time, not occurrence time.
    """
    host=row['host'];stamp=row['time'];prior=db.execute('SELECT boot,payload FROM firmware_state WHERE host=?',(host,)).fetchone()
    boot=prior[0] if prior else 1;old=json.loads(prior[1]) if prior else {};u=number(row.get('uptime_s'));old_u=number(old.get('uptime_s'))
    reboot=False
    if u is not None and old_u is not None:
        # Only a clear uptime decrease is sufficient; clock changes and
        # delayed polls must not manufacture a restart marker.
        reboot=u+2<old_u
    row['miner_restart']=bool(reboot)
    if reboot:boot+=1
    def insert(kind,line,key):
        digest=hashlib.sha256(key.encode('utf-8',errors='replace')).hexdigest()
        db.execute('INSERT OR IGNORE INTO firmware_archive(host,observed,boot,kind,line,digest) VALUES(?,?,?,?,?,?)',(host,stamp,boot,kind,line,digest))
    if reboot:insert('Observed event',f'Miner restart detected (uptime {old_u:g} → {u:g} s).','event:restart:'+str(boot))
    elif not prior:insert('Observed event','First monitor observation; earlier miner startup may not be available.','event:first')
    for a in ('btc','ltc'):
        for k in ('init_state','power_state','recovery_state'):
            key=a+'_'+k;v=row.get(key);prev=old.get(key)
            if v is not None and v!='Unknown' and v!=prev:
                insert('Observed event',f'{a.upper()} {k.replace("_"," ")}: {prev or "not previously observed"} → {v}',f'event:{stamp}:{key}:{v}')
    if isinstance(data,dict) and isinstance(data.get('logs'),list):
        for raw in data['logs']:
            if not isinstance(raw,str):continue
            for line in raw.splitlines():
                if not line.strip():continue
                # Timestamped log lines may survive reboot in a retained buffer;
                # deduplicate globally within host. Pre-SNTP lines use boot ID.
                key=('dated:' if re.match(r'^\[\d{4}-\d\d-\d\d ',line) else f'boot:{boot}:')+line
                # Preserve the original message. The previous release hashed the
                # original line before redaction, so replay of the same identity
                # can restore its original text without creating a duplicate.
                digest=hashlib.sha256(key.encode('utf-8',errors='replace')).hexdigest()
                db.execute('''INSERT INTO firmware_archive(host,observed,boot,kind,line,digest)
                    VALUES(?,?,?,?,?,?) ON CONFLICT(host,digest) DO UPDATE SET line=excluded.line
                    WHERE firmware_archive.line != excluded.line''',(host,stamp,boot,category(line),line,digest))
        row['log_archive_status']='Available'
    snapshot={k:row.get(k) for k in ['time','uptime_s']+[a+'_'+k for a in ('btc','ltc') for k in ('init_state','power_state','recovery_state')]}
    # Preserve last known states through missing or unknown values.
    for k,v in list(snapshot.items()):
        if k not in ('time','uptime_s') and v in (None,'Unknown'):snapshot[k]=old.get(k)
    # Preserve last known uptime/time through missing samples.
    if u is None and old_u is not None:snapshot.update(time=old['time'],uptime_s=old_u)
    db.execute('INSERT OR REPLACE INTO firmware_state VALUES(?,?,?)',(host,boot,json.dumps(snapshot)))

def query(db,host,kind='All',search='',limit=1500):
    where=['host=?'];params=[host]
    if kind!='All':where.append('kind=?');params.append(kind)
    if search:where.append('instr(lower(line),lower(?))>0');params.append(search)
    sql='SELECT observed,boot,kind,line FROM firmware_archive WHERE '+' AND '.join(where)+' ORDER BY id DESC'
    if limit is not None:sql+=' LIMIT ?';params.append(limit)
    return list(reversed(db.execute(sql,params).fetchall()))

def mark_chart(canvas,rows,times,X,y0,y1):
    """Shade sampled startup spans and mark observed restart; never fill data gaps."""
    for i,r in enumerate(rows):
        if r.get('startup_state')=='Startup / warm-up':
            left=X(times[i]);right=X(times[i+1]) if i+1<len(times) and times[i+1]-times[i]<=150 and rows[i+1].get('startup_state')=='Startup / warm-up' else left+2
            canvas.create_rectangle(left,y0,right,y1,fill=STARTUP_COLOR,outline='',stipple='gray50',tags='startup_mark')
        if r.get('miner_restart') is True:
            x=X(times[i]);canvas.create_line(x,y0,x,y1,fill=RESTART_COLOR,width=2,tags='restart_mark')
