"""Presentation-only chip statistics and matched-board comparisons."""
from collections import defaultdict
from statistics import mean, median, pstdev
import json
import chip_health as h

PERIODS={'15 minutes':.25,'1 hour':1,'6 hours':6,'24 hours':24,'7 days':168,'30 days':720}
DEFAULTS={'tuning_rows':'3','tuning_period':'24 hours','chip_summary':True,'chip_peers':True,'tuning_exclude_startup':True,'chip_adjust_graphs':True,'chip_remember_layout':True,'chip_tuning_collapsed':False,'chip_graph_ratio':0.5}

def config(prefs):
    p={k:prefs.get(k,v) for k,v in DEFAULTS.items()}
    for k,v in DEFAULTS.items():
        if isinstance(v,bool) and not isinstance(p[k],bool):p[k]=v
    if p['tuning_rows'] not in ('1','2','3','4','5'):p['tuning_rows']='3'
    if p['tuning_period'] not in PERIODS:p['tuning_period']='24 hours'
    ratio=h.n(p['chip_graph_ratio']);p['chip_graph_ratio']=min(.8,max(.2,ratio)) if ratio is not None else .5
    return p

def startup(p):
    u=h.n(p.get('sample_uptime_s'))
    return p.get('startup_state') in ('Startup / warm-up','Board not ready') or (u is not None and u<180)

def eligible(points,exclude):
    return [p for p in points if not p.get('missing') and not (exclude and startup(p))]

def summary(points,thresholds):
    ps=eligible(points,False)
    def vals(k):return [v for p in ps if (v:=h.n(p.get(k))) is not None]
    rates=vals('rate_ghs');temp=vals('temperature_c');errors=vals('hw_pct_5m')
    out={'count':len(ps),'rate_mean':mean(rates) if rates else None,'rate_min':min(rates) if rates else None,'rate_max':max(rates) if rates else None,'cv':100*pstdev(rates)/mean(rates) if len(rates)>1 and mean(rates)>0 else None,'temp_mean':mean(temp) if temp else None,'temp_max':max(temp) if temp else None,'hw_mean':mean(errors) if errors else None}
    for period in ('1m','5m','60m'):
        vs=vals('hw_pct_'+period);limit=h.n(thresholds.get(period));out['peak_'+period]=max(vs) if vs else None;out['over_'+period]=100*sum(v>=limit for v in vs)/len(vs) if vs and limit is not None else None
    return out

def peer_comparison(db,host,key,points):
    """Match by poll timestamp, board, complete config and rate type; exclude self.
    A peer median is calculated per poll, then averaged across matched polls.
    Best peer uses only peers with >=80% coverage of matched polls.
    """
    selected={p['time']:p for p in eligible(points,False) if h.n(p.get('rate_ghs')) is not None and all(x is not None for x in h.config(p)) and p.get('rate_kind')}
    if not selected:return None
    from datetime import datetime
    ordered=sorted(selected,key=lambda t:datetime.fromisoformat(t).timestamp())
    sql='''SELECT s.stamp,c.payload FROM samples s JOIN chips c ON c.sample_id=s.id
        WHERE s.host=? AND julianday(s.stamp)>=julianday(?) AND julianday(s.stamp)<=julianday(?)
        AND json_extract(c.payload,'$.algorithm')=? AND json_extract(c.payload,'$.chain_id')=?
        AND json_extract(c.payload,'$.chip_id')!=? ORDER BY s.id'''
    peers=defaultdict(dict)
    for stamp,raw in db.execute(sql,(host,ordered[0],ordered[-1],*key)):
        p=selected.get(stamp)
        if p is None:continue
        c=json.loads(raw);v=h.n(c.get('rate_ghs'));ident=h.identity(c)
        if ident and v is not None and h.config(c)==h.config(p) and c.get('rate_kind')==p.get('rate_kind'):peers[stamp][ident]=v
    a=[];b=[];by_chip=defaultdict(list)
    for stamp,values in peers.items():
        if not values:continue
        a.append(h.n(selected[stamp]['rate_ghs']));b.append(median(values.values()))
        for k,v in values.items():by_chip[k].append(v)
    if not a:return None
    best=max(((mean(v),k,len(v)) for k,v in by_chip.items() if len(v)>=.8*len(a)),default=None,key=lambda x:x[0])
    return {'selected':mean(a),'median':mean(b),'best':best,'matched':len(a),'eligible':len(selected),'delta_pct':100*(mean(a)/mean(b)-1) if mean(b)>0 else None}

def init_notes(db):
    db.execute('CREATE TABLE IF NOT EXISTS chip_experiment_notes(host TEXT, algorithm TEXT, chain TEXT, chip TEXT, stamp TEXT, note TEXT, PRIMARY KEY(host,algorithm,chain,chip,stamp))')

def note_key(host,key):return (host,key[0],str(key[1]),str(key[2]))

def notes_for(db,host,key,start,end):
    init_notes(db)
    return list(db.execute('SELECT stamp,note FROM chip_experiment_notes WHERE host=? AND algorithm=? AND chain=? AND chip=? AND julianday(stamp)>=julianday(?) AND julianday(stamp)<=julianday(?) ORDER BY julianday(stamp)',(*note_key(host,key),start,end)))

def save_note(db,host,key,stamp,note):
    init_notes(db)
    with db:
        if note.strip():db.execute('INSERT OR REPLACE INTO chip_experiment_notes VALUES(?,?,?,?,?,?)',(*note_key(host,key),stamp,note.strip()))
        else:db.execute('DELETE FROM chip_experiment_notes WHERE host=? AND algorithm=? AND chain=? AND chip=? AND stamp=?',(*note_key(host,key),stamp))
