"""Read-only H15 telemetry extensions; missing values are never fabricated."""
import json, re, math
from datetime import datetime

# (key, dashboard label, unit, decimal places)
DEVICE=[('core_current_a','Reported core current',' A',2),('nonce_mismatch_errors','Nonce mismatch errors','',0),('queue_drop_errors','Queue drop errors','',0),('uart_crc_errors','UART CRC errors','',0),('stale_share_errors','Stale share errors','',0),('duplicate_share_errors','Duplicate share errors','',0),('low_diff_errors','Low difficulty errors','',0),('max_chip_temp_c','Reported chip temp limit','',1),('max_board_temp_c','Reported board temp limit','',1),('max_vr_temp_c','Reported VRM temp limit','',1)]
BOARD=[('current_a','Log-measured current',' A',2),('current_est_a','Estimated current (W/V)',' A',2),('frames','ASIC frames received','',0),('candidates','ASIC candidates','',0),('bad_tags','Bad tag errors','',0),('bad_crc','CRC errors','',0),('queue_drops','Queue drops','',0),('log_rx','Log ASIC RX','',0),('log_drops','Log ASIC drops','',0),('log_tx_fail','Log TX failures','',0),('reg_eff_ths','Register estimate (BTC)',' TH/s',3),('recovery_state','Recovery state','',0),('recovery_reason','Recovery reason','',0),('recovery_attempts','Recovery attempts','',0),('recovery_retry_ms','Recovery retry',' ms',0),('recovery_last_nonce_ms','Last nonce age',' ms',0),('recovery_bad_nonce','Recovery bad nonce','',0),('recovery_duplicate','Recovery duplicates','',0),('recovery_bad_crc','Recovery CRC errors','',0),('recovery_cache_drop','Recovery cache drops','',0),('recovery_baseline_mhs','Recovery baseline',' MH/s',2),('recovery_short_mhs','Recovery short rate',' MH/s',2),('recovery_error','Recovery last error','',0)]
POOL=[('pool_hosts','Active pool(s)','',0),('pool_latency_ms','Max submission latency',' ms',0),('pool_job_age_ms','Max job age',' ms',0),('pool_hashrate','Miner-reported pool rate','',3),('pool_accepted','Pool accepted shares','',0),('pool_rejected','Pool rejected shares','',0),('pool_stale','Pool stale shares','',0),('pool_dropped','Pool dropped shares','',0),('pool_unknown','Pool unknown shares','',0),('pool_queue_depth','Pool queue depth','',0),('pool_difficulty','Pool share difficulty (single pool)','',0),('pool_backup','Using backup pool','',0)]
EXTRA_FIELDS=[x[0] for x in DEVICE]+[a+'_'+x[0] for a in ('btc','ltc') for x in BOARD+POOL if not (x[0]=='reg_eff_ths' and a=='ltc')]+['pool_status','pool_details','log_stamp']
CHIP_EXTRA=['hardware_errors_reported','tune_error_count','tune_work_count','rate_samples','rate_window_seconds','hw_rate','has_real_temp','has_real_volt','voltage_v']
TEXT_FIELDS={'pool_status','pool_details','log_stamp'}|{a+'_'+k for a in ('btc','ltc') for k in ('pool_hosts','recovery_state','recovery_reason','recovery_error')}
# Small groups keep legends legible and retain the true scale of unlike units.
GRAPHS={
 'Core current (A)':([('btc_current_a','BTC measured'),('ltc_current_a','LTC measured'),('btc_current_est_a','BTC estimate'),('ltc_current_est_a','LTC estimate')],' A',2),
 'Input voltage':([('input_v','Input voltage')],' V',3),
 'Pool latency':([('btc_pool_latency_ms','BTC max'),('ltc_pool_latency_ms','Scrypt max')],' ms',0),
 'Pool job age':([('btc_pool_job_age_ms','BTC max'),('ltc_pool_job_age_ms','Scrypt max')],' ms',0),
 'Pool share difficulty':([('btc_pool_difficulty','BTC'),('ltc_pool_difficulty','Scrypt')],'',0),
 'Pool accepted shares':([('btc_pool_accepted','BTC'),('ltc_pool_accepted','Scrypt')],'',0),
 'Pool rejected shares':([('btc_pool_rejected','BTC'),('ltc_pool_rejected','Scrypt')],'',0),
 'Pool stale / dropped':([('btc_pool_stale','BTC stale'),('ltc_pool_stale','Scrypt stale'),('btc_pool_dropped','BTC drop'),('ltc_pool_dropped','Scrypt drop')],'',0),
 'Pool queue / unknown':([('btc_pool_queue_depth','BTC queue'),('ltc_pool_queue_depth','Scrypt queue'),('btc_pool_unknown','BTC unknown'),('ltc_pool_unknown','Scrypt unknown')],'',0),
 'BTC pool hashrate':([('btc_pool_hashrate','BTC pool')],' TH/s',3),
 'Scrypt pool hashrate':([('ltc_pool_hashrate','Scrypt pool')],' GH/s',3),
 'ASIC frames':([('btc_frames','BTC'),('ltc_frames','LTC')],'',0),
 'ASIC candidates':([('btc_candidates','BTC'),('ltc_candidates','LTC')],'',0),
 'ASIC bad tags / CRC':([('btc_bad_tags','BTC tags'),('ltc_bad_tags','LTC tags'),('btc_bad_crc','BTC CRC'),('ltc_bad_crc','LTC CRC')],'',0),
 'ASIC queue drops':([('btc_queue_drops','BTC'),('ltc_queue_drops','LTC')],'',0),
 'Log ASIC RX':([('btc_log_rx','BTC'),('ltc_log_rx','LTC')],'',0),
 'Log ASIC drops / TX':([('btc_log_drops','BTC drops'),('ltc_log_drops','LTC drops'),('btc_log_tx_fail','BTC TX'),('ltc_log_tx_fail','LTC TX')],'',0),
 'Share error counters':([('stale_share_errors','Stale'),('duplicate_share_errors','Duplicate'),('low_diff_errors','Low diff')],'',0),
 'Transport errors':([('nonce_mismatch_errors','Nonce'),('queue_drop_errors','Queue'),('uart_crc_errors','UART CRC')],'',0),
 'BTC effective rate':([('btc_reg_eff_ths','Register rate'),('btc_hashrate','BTC hashrate')],' TH/s',3),
 'LTC recovery rates':([('ltc_recovery_baseline_mhs','Baseline'),('ltc_recovery_short_mhs','Short rate')],' MH/s',2),
 'LTC recovery errors':([('ltc_recovery_bad_nonce','Bad nonce'),('ltc_recovery_duplicate','Duplicate'),('ltc_recovery_bad_crc','CRC'),('ltc_recovery_cache_drop','Cache drop')],'',0),
 'LTC recovery attempts':([('ltc_recovery_attempts','Attempts')],'',0),
 'LTC recovery timing':([('ltc_recovery_retry_ms','Retry'),('ltc_recovery_last_nonce_ms','Nonce age')],' ms',0),
 'Thermal tuning limits':([('max_chip_temp_c','Chip'),('max_board_temp_c','Board'),('max_vr_temp_c','VRM')],' °C',1),
}

def number(x):
    if isinstance(x,bool): return None
    try: return x if isinstance(x,(int,float)) and math.isfinite(x) else float(x) if isinstance(x,str) and math.isfinite(float(x)) else None
    except (ValueError,TypeError,OverflowError):return None

def sum_known(values):
    vals=[number(v) for v in values];return sum(vals) if vals and all(v is not None for v in vals) else None

def parse_log(data, stamp):
    """Select latest recent SYS_MON readings only. Miner log wall clock must match PC."""
    if not isinstance(data,dict) or not isinstance(data.get('logs'),list):return {}
    t=datetime.fromisoformat(stamp).replace(tzinfo=None);result={};latest=None;seen={}
    for line in data['logs']:
        if not isinstance(line,str):continue
        match=re.match(r'\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\].*?SYS_MON: (.*)',line)
        if not match:continue
        try:ts=datetime.fromisoformat(match[1])
        except ValueError:continue
        age=(t-ts).total_seconds()
        if not -5<=age<=90:continue
        body=match[2]
        readings={}
        for alg,amps in re.findall(r'Board\d+ (LTC|BTC): [\d.]+ V \| ([\d.]+) A',body):readings[alg.lower()+'_current_a']=float(amps)
        chip=re.search(r'ASIC board=\d+ driver=(LT0051|BM1373).*?\brx=(\d+) drops=(\d+) crc=(\d+) bad_tag=(\d+) tx_fail=(\d+)',body)
        if chip:
            a='ltc' if chip[1]=='LT0051' else 'btc'
            readings.update({a+'_log_'+k:int(v) for k,v in [('rx',chip[2]),('drops',chip[3]),('tx_fail',chip[6])]})
        if readings:
            for k,v in readings.items():
                if k not in seen or ts>=seen[k]:result[k]=v;seen[k]=ts
            latest=max(latest,ts) if latest else ts
    if latest:result['log_stamp']=latest.isoformat(sep=' ')
    return result

def add_extra(row,m,pools=None,logs=None):
    for k,*_ in DEVICE:
        row[k]=(m.get('tuning_capabilities') or {}).get(k) if k.startswith('max_') else m.get('core_current_actual' if k=='core_current_a' else k)
    for a,alg in [('btc','sha256d'),('ltc','scrypt')]:
        boards=[b for b in m.get('chains') or [] if isinstance(b,dict) and b.get('algorithm')==alg]
        if len(boards)==1:
            b=boards[0];cid=b.get('id')
            for kind in ('accepted','rejected'):
                # Algorithm-tagged chain data wins over misleading legacy BTC/LTC pool fields.
                val=b.get('shares_'+kind)
                if val is None:val=m.get(f'shares_{kind}_chain_{cid}')
                row[a+'_'+kind]=val
            p=number(b.get('power_w'));v=number(b.get('volt_mv'))
            if p is not None and v is not None and v>0:row[a+'_current_est_a']=p/(v/1000)
            for k in ('frames','candidates','bad_tags','bad_crc','queue_drops'):row[a+'_'+k]=b.get(k)
            rec=b.get('recovery') or {}
            for k,*_ in BOARD:
                if k.startswith('recovery_'):
                    raw={'retry_ms':'retry_in_ms','last_nonce_ms':'last_nonce_age_ms','error':'last_error'}.get(k[9:],k[9:]);row[a+'_'+k]=rec.get(raw)
        # API's chain_0 register estimate is mislabeled on the observed H15;
        # only the aggregate register estimate matches BTC in the captured logs.
        if a=='btc' and len(boards)==1:
            rate=number(m.get('tuning_reg_eff_hashrate'))
            if rate is not None and rate>0:row['btc_reg_eff_ths']=rate/1e12
    if logs:row.update(logs)
    entries=pools.get('pools') if isinstance(pools,dict) else None
    if not isinstance(entries,list):row['pool_status']='Unavailable';return
    row['pool_status']='Available';details=[]
    for p in entries:
        if not isinstance(p,dict) or p.get('algo') not in (0,1):continue
        b=p.get('backup') if p.get('using_backup') else p
        b=b if isinstance(b,dict) else {}
        # Never persist worker identities, passwords, keys or raw API responses.
        entry={k:p.get(k) for k in ('id','slot','enabled','algo','role','weight','state','using_backup','difficulty','hashrate_hs','accepted','rejected','stale','dropped','unknown','queue_depth','epoch','job_age_ms','submit_latency_ms','last_error')}
        backup=p.get('backup') if isinstance(p.get('backup'),dict) else {}
        entry.update(host=b.get('host'),port=b.get('port'),configured_host=p.get('host'),configured_port=p.get('port'),backup_host=backup.get('host'),backup_port=backup.get('port'))
        details.append({k:v if not isinstance(v,float) or math.isfinite(v) else None for k,v in entry.items()})
    row['pool_details']=json.dumps(details,separators=(',',':'),allow_nan=False)
    for a,n,div in [('btc',0,1e12),('ltc',1,1e9)]:
        active=[p for p in details if p['algo']==n and p['enabled'] and p['state']==4]
        row[a+'_pool_hosts']='; '.join(f"{p['host']}:{p['port']}" for p in active if p['host'] and p['port']) or None
        for k,raw in [('latency_ms','submit_latency_ms'),('job_age_ms','job_age_ms')]:
            vals=[number(p[raw]) for p in active];row[a+'_pool_'+k]=max(vals) if vals and all(v is not None for v in vals) else None
        for k in ('accepted','rejected','stale','dropped','unknown','queue_depth'):
            row[a+'_pool_'+k]=sum_known([p[k] for p in active])
        rate=sum_known([p['hashrate_hs'] for p in active]);row[a+'_pool_hashrate']=rate/div if rate is not None else None
        if len(active)==1:row[a+'_pool_difficulty']=active[0]['difficulty']
        if active and all(isinstance(p['using_backup'],bool) for p in active):row[a+'_pool_backup']=any(p['using_backup'] for p in active)
