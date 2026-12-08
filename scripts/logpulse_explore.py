#!/usr/bin/env python3
"""LogPulse Milestone 1: profile parsed CSVs, independently by dataset/run.
Python 3.9+, standard library only. No anomaly detection or model training.
"""
import argparse
import csv
import json
import math
import random
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

FORMATS = {
    'openstack': '[Origin] Date Time PID Level Component [Context] Message',
    'hdfs': 'Date(YYMMDD) Time(HHMMSS) ExecutionID Level Component: Message',
    'bgl': 'Label Epoch Date Node LocalTimestamp NodeRepeat Type Component Level Message',
}
REQUIRED = {'dataset','run_id','timestamp','service','component','level','message','raw_log','log_id','line_number','attributes','resource_ids'}
METRICS = {'latency_ms':'HTTP latency (ms)', 'operation_duration_ms':'Operation duration (ms)', 'response_bytes':'HTTP response length (bytes)', 'physical_ram_mb':'Physical RAM (MB)', 'used_ram_mb':'Reported allocated/accounted RAM (MB)', 'physical_disk_gb':'Physical disk (GB)', 'used_disk_gb':'Reported allocated/accounted disk (GB)', 'total_vcpus':'Total vCPUs', 'used_vcpus':'Reported allocated/accounted vCPUs', 'block_size_bytes':'Block size (bytes)'}
RULES = [
 ('Timeout', r'\b(?:timeouts?|timed out|time out)\b'),
 ('Memory / hardware error', r'\b(?:parity|ecc|machine check|tlb|memory error|hardware error|out of memory)\b'),
 ('Connectivity issue', r'\b(?:connection refused|connection reset|connection failed|failed to connect|unreachable|socket error|broken pipe)\b'),
 ('Authentication issue', r'\b(?:unauthorized|authentication fail\w*|unable to validate token|failed to fetch token|validating token|permission denied)\b'),
 ('Exception / failure', r'\b(?:exception|traceback|failed|failure|fatal|error)\b'),
 ('Retry / restart', r'\b(?:retr(?:y|ies|ying|ied)|restart\w*|reboot\w*)\b'),
 ('VM lifecycle', r'\b(?:VM (?:started|stopped|paused|resumed)|instance (?:spawned|destroyed)|terminating instance|spawn the instance|build instance)\b'),
 ('Resource accounting', r'\b(?:final resource view|total usable vcpus|total memory:|total disk:|total vcpu:|attempting claim|claim successful)\b'),
 ('Block allocation', r'\ballocateBlock\b'),
 ('Block reception', r'\b(?:receiving|received) block\b'),
 ('Block deletion', r'\b(?:deleting block|NameSystem\.delete)\b'),
 ('Block verification', r'\bverification (?:succeeded|successful)\b'),
 ('Block serving', r'\bserved block\b'),
 ('Block map update', r'\baddStoredBlock\b'),
 ('Packet responder termination', r'\bPacketResponder.*\bterminating\b'),
]
RULES = [(name,re.compile(p,re.I)) for name,p in RULES]
MASKS = [
 (r'\b(?:req-)?[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\b','<UUID>'),
 (r'\bblk_-?\d+\b','<BLOCK>'),
 (r'(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?(?![\d.])','<IP>'),
 (r'\b[0-9a-fA-F]{16,}\b','<HEX>'),
 (r'\b0x[0-9a-fA-F]+\b','<HEX>'),
 (r'(?<![\w.])-?\d+(?:\.\d+)?(?![\w.])','<NUM>'),
]
MASKS = [(re.compile(p),v) for p,v in MASKS]

def pattern(row):
    msg = row['message']
    if row.get('http_method') and row.get('http_path'):
        msg = row['http_method'] + ' ' + row['http_path'] + ' status=' + str(row.get('status_code') or '?')
        # Keep HTTP status as a semantic distinction; mask path IDs only.
        path, status = msg.rsplit(' status=',1)
        for regex, value in MASKS: path = regex.sub(value,path)
        return path + ' status=' + status
    for regex,value in MASKS: msg = regex.sub(value,msg)
    return ' '.join(msg.split())[:500]

def event(row):
    if row.get('http_method') and row.get('status_code'):
        code = row['status_code']
        return 'HTTP ' + code[0] + 'xx response' if code.isdigit() and len(code)==3 else 'HTTP response'
    for name,regex in RULES:
        if regex.search(row['message']): return name
    return 'Other / unclassified'

def evidence(row):
    return {k:row.get(k) for k in ('log_id','source_file','line_number','timestamp','service','component','level','raw_log')}

def number(value):
    try:
        x=float(value)
        return x if math.isfinite(x) and x>=0 else None
    except (ValueError,TypeError): return None

class Stats:
    """Exact count, mean, min and max; bounded deterministic reservoir for percentiles."""
    def __init__(self):
        self.n=0; self.total=0.; self.lo=None; self.hi=None; self.sample=[]; self.rng=random.Random(42)
    def add(self,x):
        self.n+=1; self.total+=x
        self.lo=x if self.lo is None else min(x,self.lo)
        self.hi=x if self.hi is None else max(x,self.hi)
        if len(self.sample)<10000: self.sample.append(x)
        else:
            i=self.rng.randrange(self.n)
            if i<len(self.sample): self.sample[i]=x
    def result(self):
        data=sorted(self.sample)
        def q(p):
            k=(len(data)-1)*p; a=int(k); b=min(a+1,len(data)-1)
            return round(data[a]+(data[b]-data[a])*(k-a),4)
        return {'count':self.n,'mean':round(self.total/self.n,4),'min':self.lo,'max':self.hi,'p50':q(.5),'p95':q(.95),'p99':q(.99),'percentiles_approximate':self.n>len(data)}

class Group:
    def __init__(self,fields,max_patterns):
        self.fields=fields; self.cap=max_patterns; self.n=0; self.levels=Counter(); self.raw_levels=Counter(); self.services=defaultdict(Counter); self.components=defaultdict(Counter); self.events=Counter(); self.examples={}; self.patterns=Counter(); self.pattern_examples={}; self.untracked=0; self.coverage=Counter(); self.attrs=Counter(); self.status=Counter(); self.labels=Counter(); self.stats=defaultdict(Stats); self.service_stats=defaultdict(lambda:defaultdict(Stats)); self.first=None; self.last=None; self.prev=None; self.quality=Counter(); self.sample=None; self.sources=Counter(); self.source_prev={}; self.hosts=Counter(); self.bgl_labels=Counter(); self.windows=Counter()
    def add(self,r):
        self.n+=1; self.sources[r.get('source_file') or '(unknown)']+=1
        if self.sample is None: self.sample=evidence(r)
        level=r['level'] or 'UNKNOWN'; service=r['service'] or '(unknown)'; comp=r['component'] or '(unknown)'
        self.levels[level]+=1; self.raw_levels[r.get('level_raw') or '(missing)']+=1
        for c in (self.services[service],self.components[(service,comp)]):
            c['logs']+=1; c[level]+=1
        for field in self.fields:
            if r.get(field) not in (None,'','[]','{}','null'): self.coverage[field]+=1
        for field in REQUIRED:
            if field not in ('service','message') and not r.get(field): self.quality['missing_'+field]+=1
        try:
            t=datetime.fromisoformat(r['timestamp']); self.first=t if self.first is None else min(self.first,t); self.last=t if self.last is None else max(self.last,t)
            if self.prev is not None and t<self.prev: self.quality['out_of_order_timestamps']+=1
            self.prev=t
        except (ValueError,TypeError): self.quality['invalid_or_incompatible_timestamp']+=1
        src=r.get('source_file') or '(unknown)'
        try:
            line=int(r['line_number']); prev=self.source_prev.get(src,0)
            if line>prev+1: self.quality['source_line_gaps_observed']+=line-prev-1
            elif line<=prev: self.quality['non_increasing_source_line_numbers']+=1
            self.source_prev[src]=line
        except (TypeError,ValueError): self.quality['invalid_line_number']+=1
        try:
            attrs=json.loads(r['attributes'] or '{}'); ids=json.loads(r['resource_ids'] or '[]')
            if not isinstance(attrs,dict) or not isinstance(ids,list): raise ValueError('wrong JSON type')
        except (ValueError,TypeError):
            self.quality['invalid_json_fields']+=1; attrs={}; ids=[]
        for k,v in attrs.items():
            if v not in (None,'',[],{}): self.attrs[k]+=1
        if r.get('host'): self.hosts[r['host']]+=1
        if r.get('ground_truth') in ('0','1'): self.labels[r['ground_truth']]+=1
        else: self.labels['unlabeled']+=1
        if r.get('label_code'): self.bgl_labels[r['label_code']]+=1
        code=r.get('status_code')
        if code:
            self.status[code]+=1; self.services[service]['http_requests']+=1
            if code.startswith('4'): self.services[service]['http_4xx']+=1
            if code.startswith('5'): self.services[service]['http_5xx']+=1
        cat=event(r); self.events[cat]+=1; self.examples.setdefault(cat,evidence(r)); self.services[service]['event:'+cat]+=1
        if level in ('ERROR','CRITICAL','WARNING'):
            self.examples.setdefault('Severity '+level,evidence(r))
        p=(service,comp,pattern(r))
        if p in self.patterns or len(self.patterns)<self.cap:
            self.patterns[p]+=1; self.pattern_examples.setdefault(p,evidence(r))
        else: self.untracked+=1
        for k in METRICS:
            v=r.get(k) if k in r else attrs.get(k)
            if v not in (None,''):
                x=number(v)
                if x is None: self.quality['invalid_metric_'+k]+=1
                else:
                    self.stats[k].add(x); self.service_stats[service][k].add(x)
    def result(self,top):
        def summarize(c):
            n=c['logs']; req=c['http_requests']
            return {'logs':n,'severity_counts':{k:v for k,v in c.items() if k not in ('logs','http_requests','http_4xx','http_5xx') and not k.startswith('event:')},'error_or_critical_log_pct':round(100*(c['ERROR']+c['CRITICAL'])/n,4),'warning_log_pct':round(100*c['WARNING']/n,4),'http_requests':req,'http_4xx_pct':round(100*c['http_4xx']/req,4) if req else None,'http_5xx_pct':round(100*c['http_5xx']/req,4) if req else None,'event_counts':{k[6:]:v for k,v in c.items() if k.startswith('event:')}}
        return {'total_logs':self.n,'source_files':dict(self.sources),'first_timestamp':self.first.isoformat() if self.first else None,'last_timestamp':self.last.isoformat() if self.last else None,'duration_seconds':(self.last-self.first).total_seconds() if self.first and self.last else None,'columns':self.fields,'field_coverage':{k:{'present':self.coverage[k],'missing_or_empty':self.n-self.coverage[k],'coverage_pct':round(100*self.coverage[k]/self.n,3)} for k in self.fields},'attribute_coverage':dict(self.attrs),'severity_counts':dict(self.levels),'original_severity_counts':dict(self.raw_levels),'overall_error_or_critical_log_pct':round(100*(self.levels['ERROR']+self.levels['CRITICAL'])/self.n,4),'overall_warning_log_pct':round(100*self.levels['WARNING']/self.n,4),'services':{k:{**summarize(c),'metrics':{m:self.service_stats[k][m].result() for m in self.service_stats[k]}} for k,c in sorted(self.services.items(),key=lambda x:-x[1]['logs'])},'components':[{'service':s,'component':c,**summarize(v)} for (s,c),v in sorted(self.components.items(),key=lambda x:-x[1]['logs'])],'event_counts':dict(self.events.most_common()),'event_evidence':self.examples,'top_patterns':[{'service':s,'component':c,'pattern':p,'count':n,'evidence':self.pattern_examples[(s,c,p)]} for (s,c,p),n in self.patterns.most_common(top)],'tracked_distinct_patterns':len(self.patterns),'untracked_pattern_rows':self.untracked,'http_status_counts':dict(self.status),'metrics':{k:{'description':METRICS[k],**v.result()} for k,v in self.stats.items()},'top_hosts':dict(self.hosts.most_common(top)),'distinct_known_hosts':len(self.hosts),'ground_truth_counts':dict(self.labels),'label_code_counts':dict(self.bgl_labels),'quality':dict(self.quality),'sample_raw_log':self.sample}

def markdown(report):
    lines=['# LogPulse — Milestone 1: Dataset exploration','', 'Source CSV: `'+report['input_csv']+'`','', 'Event categories are heuristic, mutually exclusive and first-match; patterns are regex-masked previews, not Drain3 templates. Counts are log records, not incident counts. Labels are reported for evaluation only. Optional metrics are omitted if unavailable. Percentiles are estimated for metrics with over 10,000 observations.','']
    def add(*a): lines.extend(a)
    def table(headers,rows):
        def safe(v): return str(v if v is not None else 'N/A').replace('|','\\|').replace('\n',' ')
        add('| '+' | '.join(headers)+' |','| '+' | '.join(['---']*len(headers))+' |')
        for row in rows: add('| '+' | '.join(safe(v) for v in row)+' |')
        add('')
    for g in report['groups']:
        add('## '+g['dataset']+' / '+g['run_id'],'', '**Logs:** '+str(g['total_logs'])+'  ', '**Time range:** '+str(g['first_timestamp'])+' to '+str(g['last_timestamp'])+'  ', '**Duration (seconds):** '+str(g['duration_seconds'])+'  ', '**Raw format:** `'+g['raw_format']+'`','', '**Example raw log:**','', '```text',g['sample_raw_log']['raw_log'],'```','', '### Structure and field availability','')
        table(['Field','Present','Missing/empty','Coverage %'],((k,v['present'],v['missing_or_empty'],v['coverage_pct']) for k,v in g['field_coverage'].items()))
        add('### Services and severity','',f"Overall ERROR/CRITICAL log rate: {g['overall_error_or_critical_log_pct']}%; warning log rate: {g['overall_warning_log_pct']}%.",'')
        table(['Service','Logs','Error/critical %','Warning %','HTTP requests','HTTP 4xx %','HTTP 5xx %'],((k,v['logs'],v['error_or_critical_log_pct'],v['warning_log_pct'],v['http_requests'],v['http_4xx_pct'],v['http_5xx_pct']) for k,v in g['services'].items()))
        table(['Component','Service','Logs','Error/critical %','Warning %'],((v['component'],v['service'],v['logs'],v['error_or_critical_log_pct'],v['warning_log_pct']) for v in g['components']))
        table(['Severity','Count'],g['severity_counts'].items())
        add('### Key event categories','')
        table(['Event category','Count','Example line'],((k,v,g['event_evidence'][k]['line_number']) for k,v in g['event_counts'].items()))
        add('### Frequent event patterns','')
        table(['Component','Masked pattern','Count','Example line'],((p['component'],p['pattern'].replace('<','&lt;'),p['count'],p['evidence']['line_number']) for p in g['top_patterns']))
        if g['untracked_pattern_rows']: add(f"Pattern cap reached: {g['untracked_pattern_rows']} rows have untracked patterns; top list is limited to tracked patterns.",'')
        add('### Available numerical metrics','')
        table(['Metric','Count','Mean','Min','Max','P50','P95','P99'],((v['description'],v['count'],v['mean'],v['min'],v['max'],v['p50'],v['p95'],v['p99']) for v in g['metrics'].values()))
        if not g['metrics']: add('No numerical performance metrics were extracted for this run. Log-derived counts and severity rates remain available.','')
        if g['http_status_counts']: table(['HTTP status','Count'],g['http_status_counts'].items())
        add('### Evidence examples','')
        for k,v in g['event_evidence'].items():
            add('**'+k+'** — '+str(v['timestamp'])+' | '+str(v['source_file'])+':'+str(v['line_number']),'','```text',v['raw_log'],'```','')
        add('### Labels and data quality','', 'Labels: `'+json.dumps(g['ground_truth_counts'])+'`','', 'Observed quality issues: `'+json.dumps(g['quality'])+'`','', 'Source-line gaps are observations within the CSV, not a verified parse failure rate; consult the original parser profile. Resource accounting is not measured CPU utilization.','')
    return '\n'.join(lines)+'\n'

def explore(path,out,top,cap):
    groups={}
    with path.open(encoding='utf-8-sig',newline='') as f:
        reader=csv.DictReader(f); fields=reader.fieldnames or []
        if REQUIRED-set(fields): raise ValueError(f'{path}: missing columns {sorted(REQUIRED-set(fields))}; run logpulse_parse.py first')
        for row in reader:
            if None in row or any(v is None for v in row.values()): raise ValueError(f'{path}: malformed CSV record near physical line {reader.line_num}')
            key=(row['dataset'],row['run_id'])
            if key not in groups: groups[key]=Group(fields,cap)
            groups[key].add(row)
    if not groups: raise ValueError(f'{path}: no records')
    report={'input_csv':str(path),'groups':[{'dataset':d,'run_id':r,'raw_format':FORMATS.get(d,'Unknown'),**g.result(top)} for (d,r),g in groups.items()]}
    profile=path.with_suffix('.profile.json')
    if profile.exists(): report['original_parser_profile']=json.loads(profile.read_text(encoding='utf-8'))
    out.mkdir(parents=True,exist_ok=True)
    stem=path.stem
    (out/(stem+'.exploration.json')).write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf-8')
    (out/(stem+'.exploration.md')).write_text(markdown(report),encoding='utf-8')
    for g in report['groups']:
        print(f"{g['dataset']} / {g['run_id']}: {g['total_logs']:,} logs | {len(g['services'])} services | {len(g['components'])} service-components | {len(g['event_counts'])} event categories")
        print('  Metrics:', ', '.join(g['metrics']) or 'log-derived counts and rates only')
        print('  Quality:', g['quality'] or 'no issues flagged by these checks')
    print('  Reports:',out/(stem+'.exploration.md'), 'and JSON')

def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--input',type=Path,nargs='+',required=True); p.add_argument('--output-dir',type=Path,default=Path('outputs/exploration')); p.add_argument('--top',type=int,default=20); p.add_argument('--max-patterns',type=int,default=20000); a=p.parse_args()
    if a.top<1 or a.max_patterns<1: p.error('top and max-patterns must be positive')
    if len({x.stem for x in a.input})!=len(a.input): p.error('Input basenames must be distinct to avoid overwriting reports')
    for path in a.input: explore(path,a.output_dir,a.top,a.max_patterns)
if __name__=='__main__': main()
