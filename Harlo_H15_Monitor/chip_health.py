"""Read-only chip diagnostics. Rates use algorithm-specific counters, not pool shares."""
from collections import deque
from datetime import datetime, timedelta, timezone
from itertools import groupby
import math, json
from statistics import median

WINDOWS=(60,300,3600)
FIELDS=['rate_ghs','rate_kind','hw_since_boot_pct','hw_pct_1m','hw_pct_5m','hw_pct_60m','board_set_mv','board_mode','health','health_basis','rate_status','sample_uptime_s']

def n(v):
    if isinstance(v,bool):return None
    try:
        x=float(v);return x if math.isfinite(x) and x>=0 else None
    except (TypeError,ValueError,OverflowError):return None

def identity(c):
    if c.get('algorithm') not in ('BTC','LTC') or c.get('chain_id') is None or c.get('chip_id') is None:return None
    return (c['algorithm'],c['chain_id'],c['chip_id'])

def display_rate_unit(algorithm):
    """Presentation only: canonical stored chip rate remains GH/s."""
    return {'BTC':'TH/s','LTC':'MH/s'}.get(algorithm,'GH/s')

def display_rate(value,algorithm):
    value=n(value)
    if value is None:return None
    return value/1000 if algorithm=='BTC' else value*1000 if algorithm=='LTC' else value


def counters(c):
    if c.get('algorithm')=='BTC':e,v=n(c.get('tune_error_count')),n(c.get('tune_work_count'))
    elif c.get('algorithm')=='LTC':e,v=n(c.get('hardware_errors_reported')),n(c.get('verified_nonces'))
    else:return None
    return (e,v) if e is not None and v is not None else None

def rate(e,v):return 100*e/(e+v) if e+v>0 else None

def enrich(c,row):
    a=c.get('algorithm');p=a.lower() if a in ('BTC','LTC') else ''
    if a=='BTC':
        r=n(c.get('effective_hashrate_raw'));kind='BTC effective'
        if r is None:r=n(c.get('hashrate_raw'));kind='BTC reported'
    elif a=='LTC':
        r=n(c.get('estimated_hashrate_mhs'));r=r/1000 if r is not None else None;kind='LTC local estimate'
    else:r=None;kind=None
    c['rate_ghs']=r;c['rate_kind']=kind if r is not None else None;c['rate_status']=None
    counts=counters(c);c['hw_since_boot_pct']=rate(*counts) if counts else None
    c['sample_uptime_s']=row.get('uptime_s')
    c['board_set_mv']=row.get(p+'_set_voltage_mv') if p else None;c['board_mode']=row.get(p+'_mode') if p else None
    for k in ('hw_pct_1m','hw_pct_5m','hw_pct_60m'):c[k]=None
    return c

def config(c):return (c.get('frequency_mhz'),c.get('board_set_mv'),c.get('board_mode'))

def classify(c):
    # Only fresh interval rates classify errors; boot totals are context, not alarms.
    v=n(c.get('hw_pct_5m'));basis='5 min'
    if v is None:v=n(c.get('hw_pct_1m'));basis='1 min'
    if v is None:return 'Collecting',None
    return ('Severe' if v>=25 else 'High' if v>=10 else 'Elevated' if v>=2 else 'Low errors'),basis

def poll_gap(interval):return max(15,interval*2.5)

def restart_gap(interval):return max(120,poll_gap(interval))

def same_boot(old_u,up,elapsed):
    # Uptime can be rounded and fetched slightly later than the poll timestamp.
    # Unknown uptime is not sufficient evidence to resume across a restart.
    return old_u is not None and up is not None and up>=old_u and abs((up-old_u)-elapsed)<=10

class Tracker:
    def __init__(self):self.series={};self.last_time=None;self.last_uptime=None
    def reset(self):self.series.clear();self.last_time=None;self.last_uptime=None
    def restore(self,db,row,interval):
        """Replay recent host-scoped saved counter samples, including offline boundaries.

        Does not write or alter existing records. Call before the first live poll
        is processed; the live poll itself must still pass continuity checks.
        """
        self.reset()
        end=datetime.fromisoformat(row['time']).timestamp()
        cutoff=datetime.fromtimestamp(end-3600-2*restart_gap(interval),timezone.utc).isoformat()
        rows=db.execute('''SELECT s.id,s.payload,c.payload FROM
            (SELECT id,payload FROM samples WHERE host=? AND julianday(stamp)>=julianday(?)
            AND julianday(stamp)<julianday(?) ORDER BY id DESC LIMIT 2000) s
            LEFT JOIN chips c ON c.sample_id=s.id ORDER BY s.id''',(row['host'],cutoff,row['time']))
        for _,group in groupby(rows,key=lambda x:x[0]):
            batch=list(group);saved=json.loads(batch[0][1]);chips=[json.loads(x[2]) for x in batch if x[2] is not None]
            self.replay(saved,chips,interval)

    def replay(self,row,chips,interval):
        """Use the same continuity rules for live restoration and history."""
        saved_interval=n(row.get('chip_poll_interval_s'))
        step=saved_interval if saved_interval is not None and 3<=saved_interval<=60 else interval
        elapsed=datetime.fromisoformat(row['time']).timestamp()-self.last_time if self.last_time is not None else 0
        resumed=bool(row.get('chip_tracker_restart')) or elapsed>poll_gap(step)
        self.update(row,chips,step,resume=resumed)

    def update(self,row,chips,interval,resume=False):
        if row.get('status')!='online':self.reset();return
        t=datetime.fromisoformat(row['time']).timestamp();up=n(row.get('uptime_s'));gap=poll_gap(interval)
        if self.last_time is not None:
            elapsed=t-self.last_time
            if (elapsed<=0 or elapsed>(restart_gap(interval) if resume else gap)
                or (up is not None and self.last_uptime is not None and up<self.last_uptime)
                or (resume and not same_boot(self.last_uptime,up,elapsed))):self.reset()
        self.last_time=t;self.last_uptime=up
        seen=set()
        for c in chips:
            enrich(c,row);key=identity(c);counts=counters(c)
            if key is None:continue
            if key in seen:self.series.pop(key,None);continue
            seen.add(key)
            if counts is None:self.series.pop(key,None)
            else:
                q=self.series.setdefault(key,deque());cfg=config(c);e,v=counts
                if q and (e<q[-1][1] or v<q[-1][2] or cfg!=q[-1][3] or (resume and any(x is None for x in cfg))):q.clear()
                q.append((t,e,v,cfg))
                while len(q)>1 and q[1][0]<=t-3600:q.popleft()
                # Choose the last sample at/before the window boundary; allow only a bounded age error.
                for sec,label in zip(WINDOWS,('1m','5m','60m')):
                    target=t-sec;base=next((x for x in reversed(q) if x[0]<=target),None)
                    # If a short verified restart straddled the boundary, use
                    # the nearest actual sample within the ordinary tolerance
                    # for the longer windows. Never interpolate counters, and
                    # never shorten the 1-minute window or skip warm-up.
                    if base is not None and target-base[0]>gap and sec>60:
                        after=next((x for x in q if x[0]>target),None)
                        if after is not None and after[0]-target<=gap:base=after
                    if base is not None and abs(target-base[0])<=gap:
                        c['hw_pct_'+label]=rate(e-base[1],v-base[2])
            native=n(c.get('hw_rate_1m'))
            if c.get('algorithm')=='BTC' and native is not None and native<=100 and c.get('shares_1m')!=0:
                c['hw_pct_1m']=native
            c['health'],c['health_basis']=classify(c)
        flag_rates(chips)
        for key in list(self.series):
            if key not in seen:del self.series[key]

def flag_rates(chips):
    # Compare only same board, same frequency and same reported rate type.
    # Relative outlier indicator, not a diagnosis of a damaged chip.
    groups={}
    for c in chips:
        k=identity(c);r=n(c.get('rate_ghs'));f=n(c.get('frequency_mhz'))
        if k and r is not None and f is not None and f>0 and c.get('rate_kind'):
            groups.setdefault((k[:2],f,c['rate_kind']),[]).append(c)
    for group in groups.values():
        if len(group)<3:continue
        mid=median(c['rate_ghs'] for c in group)
        if mid<=0:continue
        for c in group:
            c['rate_status']='Low vs peers' if c['rate_ghs']<.7*mid else 'Typical'
            if c['rate_status']=='Low vs peers' and c.get('health') not in ('Severe','High','Elevated'):
                c['health']='Low rate'

def tuning_signature(row,chips):
    out={}
    for a in ('btc','ltc'):
        for k in ('frequency_mhz','set_voltage_mv','mode'):
            v=row.get(a+'_'+k)
            if v is not None:out[a.upper()+' '+k]=v
    for c in chips:
        key=identity(c);v=c.get('frequency_mhz')
        if key and v is not None:out[f'{key[0]} chain {key[1]} chip {key[2]} MHz']=v
    return out

def changes(old,new):
    return [f'{k}: {old[k]} → {new[k]}' for k in sorted(old.keys()&new.keys()) if old[k]!=new[k]]

def hits(chips,thresholds):
    out={}
    for c in chips:
        key=identity(c)
        if key is None:continue
        for period in ('1m','5m','60m'):
            limit=n(thresholds.get(key[0].lower()+'_chip_'+period));v=n(c.get('hw_pct_'+period))
            if limit is not None and limit<=100 and v is not None and v>=limit:
                out[(key,period)]=(f'{key[0]} chain {key[1]} chip {key[2]} HW {period}',v,limit)
    return out

def runs(points):
    """Contiguous observed configurations; never infer exact change time."""
    groups=[];previous=None
    for p in points:
        if p.get('missing'):
            if groups and not groups[-1].get('closed'):groups[-1]['closed']=True
            previous=None;continue
        if previous is not None:
            elapsed=(datetime.fromisoformat(p['time'])-datetime.fromisoformat(previous['time'])).total_seconds()
            u=n(p.get('sample_uptime_s'));old_u=n(previous.get('sample_uptime_s'))
            if elapsed<=0 or elapsed>150 or (u is not None and old_u is not None and u<old_u):groups[-1]['closed']=True
        previous=p;cfg=config(p)
        if not groups or groups[-1].get('closed') or groups[-1]['config']!=cfg:
            groups.append(dict(config=cfg,start=p['time'],end=p['time'],count=0,rate_sum=0.,rate_n=0,error_sum=0.,error_n=0))
        g=groups[-1];g['end']=p['time'];g['count']+=1
        for key,prefix in [('rate_ghs','rate'),('hw_pct_5m','error')]:
            v=n(p.get(key))
            if v is not None:g[prefix+'_sum']+=v;g[prefix+'_n']+=1
    return groups

def read_history(db,host,key,cutoff,limit=20000,interval=15,end=None):
    """Recover missing calculated rates for the displayed chip from raw counters.

    Read a separate pre-range warm-up so the selected period does not reset the
    rolling calculations. No writes: existing samples/CSV remain unmodified.
    Preserve saved valid values, and keep unverifiable gaps blank.
    """
    # Select the visible range first, then up to 2,000 preceding samples for
    # rolling windows. Use the earliest visible timestamp even when capped.
    rows=db.execute('''WITH visible AS (
        SELECT id,stamp,payload FROM samples WHERE host=? AND julianday(stamp)>=julianday(?) AND (? IS NULL OR julianday(stamp)<=julianday(?))
        ORDER BY id DESC LIMIT ?),
        warmup AS (SELECT id,stamp,payload FROM samples WHERE host=? AND id<(SELECT min(id) FROM visible)
        AND julianday(stamp)>= (SELECT min(julianday(stamp)) FROM visible)-3900.0/86400
        ORDER BY id DESC LIMIT 2000),
        chosen AS (SELECT id,payload,1 AS visible FROM visible UNION ALL SELECT id,payload,0 FROM warmup)
        SELECT s.id,s.payload,c.payload,s.visible FROM chosen s
        LEFT JOIN chips c ON c.sample_id=s.id AND json_extract(c.payload,'$.algorithm')=?
        AND json_extract(c.payload,'$.chain_id')=? AND json_extract(c.payload,'$.chip_id')=? ORDER BY s.id''',(host,cutoff,end,end,limit,host,*key))
    result=[];tracker=Tracker()
    for _,group in groupby(rows,key=lambda x:x[0]):
        batch=list(group);_,raw,chip,visible=batch[0];r=json.loads(raw)
        if len(batch)!=1 or not chip or r.get('status')!='online':
            tracker.replay(r,[],interval)
            if visible:result.append(dict(time=r['time'],missing=True,startup_state=r.get('startup_state'),miner_restart=r.get('miner_restart')))
            continue
        c=json.loads(chip);derived=dict(c)
        tracker.replay(r,[derived],interval)
        if not visible:continue
        if 'rate_ghs' not in c:
            enrich(c,r)
            if c.get('algorithm')=='BTC':c['hw_pct_1m']=n(c.get('hw_rate_1m'))
        c.setdefault('sample_uptime_s',r.get('uptime_s'))
        recovered=[]
        for k in ('hw_pct_1m','hw_pct_5m','hw_pct_60m'):
            if n(c.get(k)) is None and n(derived.get(k)) is not None and all(x is not None for x in config(derived)):
                c[k]=derived[k];recovered.append(k)
        if recovered:c['recovered_windows']=recovered
        c.update(startup_state=r.get('startup_state'),miner_restart=r.get('miner_restart'))
        result.append(c)
    return result
