#!/usr/bin/env python3
"""LogPulse Milestone 1 dashboard. Run: streamlit run logpulse_dashboard.py"""
from pathlib import Path
import io
import json
import re
import sys
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

SCHEMA = '''log_id dataset run_id source_file line_number origin_log timestamp timestamp_utc epoch_seconds service component level level_raw host execution_id request_id resource_ids message http_method http_path status_code latency_ms response_bytes operation_duration_ms attributes ground_truth label_code raw_log'''.split()
GROUPS = {
    'Provenance': 'log_id dataset run_id source_file line_number origin_log',
    'Temporal': 'timestamp timestamp_utc epoch_seconds',
    'System': 'service component host',
    'Severity': 'level level_raw',
    'Correlation': 'execution_id request_id resource_ids',
    'Content': 'message raw_log',
    'Performance': 'http_method http_path status_code latency_ms response_bytes operation_duration_ms',
    'Extensibility': 'attributes',
    'Evaluation': 'ground_truth label_code',
}
FIELD_GROUP = {f:g for g, fields in GROUPS.items() for f in fields.split()}
LEVEL_COLORS = {'INFO':'#38bdf8','DEBUG':'#94a3b8','WARNING':'#fbbf24','ERROR':'#f87171','CRITICAL':'#c084fc','UNKNOWN':'#64748b'}
COLORS = ['#38bdf8','#a78bfa','#2dd4bf','#fbbf24','#f87171','#94a3b8']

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



def parse_json(s, expected):
    try:
        v=json.loads(s)
        return v if isinstance(v,expected) else None
    except (ValueError,TypeError):
        return None


def prepare(source):
    """Load one parsed CSV; retain all source fields verbatim as strings."""
    df=pd.read_csv(source,dtype=str,keep_default_na=False,encoding='utf-8-sig')
    missing=set(SCHEMA)-set(df.columns)
    if missing: raise ValueError('Missing schema columns: '+', '.join(sorted(missing)))
    if df.empty: raise ValueError('CSV contains no log records.')
    df=df[SCHEMA].copy()
    # Keep the source timestamp unchanged. Use UTC only when a whole run has it.
    df['_local']=pd.to_datetime(df.timestamp,format='ISO8601',errors='coerce')
    df['_utc']=pd.to_datetime(df.timestamp_utc,format='ISO8601',errors='coerce',utc=True).dt.tz_localize(None)
    df['_line']=pd.to_numeric(df.line_number,errors='coerce')
    df['_status']=pd.to_numeric(df.status_code,errors='coerce')
    df['_http']=df['_status'].between(100,599)&df['_status'].mod(1).eq(0)&df.http_method.ne('')
    df['_error']=df.level.isin(['ERROR','CRITICAL'])
    df['_warning']=df.level.eq('WARNING')
    df['_4xx']=df['_http']&df['_status'].between(400,499)
    df['_5xx']=df['_http']&df['_status'].between(500,599)
    attrs=df.attributes.map(lambda x:parse_json(x,dict))
    df['_bad_json']=attrs.isna()|df.resource_ids.map(lambda x:parse_json(x,list) is None)
    for k in METRICS:
        vals=df[k] if k in df else attrs.map(lambda a:a.get(k) if a is not None else None)
        vals=pd.to_numeric(vals,errors='coerce')
        df['_m_'+k]=vals.where(vals.ge(0)&vals.lt(float('inf')))
    # Same heuristics and masks as logpulse_explore.py, not Drain3.
    inputs=df[['message','http_method','http_path','status_code']].to_dict('records')
    df['_event']=[event(r) for r in inputs]
    df['_pattern']=[pattern(r) for r in inputs]
    return df

@st.cache_data(show_spinner='Reading and profiling parsed logs...')
def load_path(path,mtime,size):
    return prepare(path)

@st.cache_data(show_spinner='Reading and profiling uploaded logs...')
def load_upload(data):
    return prepare(io.BytesIO(data))


def count_table(series, name, include_blank=False):
    if not include_blank: series=series[series.ne('')]
    return series.value_counts().rename_axis(name).reset_index(name='Logs')


def coverage(df):
    rows=[]
    for col in SCHEMA:
        n=int((~df[col].isin(['','[]','{}','null'])).sum())
        rows.append([col,FIELD_GROUP[col],n,len(df)-n,100*n/len(df) if len(df) else 0])
    return pd.DataFrame(rows,columns=['Field','Group','Present','Missing / empty','Coverage %'])


def summary(df,keys):
    t=df.groupby(keys,dropna=False).agg(Logs=('log_id','size'),Errors=('_error','sum'),Warnings=('_warning','sum'),Requests=('_http','sum'),HTTP4xx=('_4xx','sum'),HTTP5xx=('_5xx','sum')).reset_index()
    t['Error / critical %']=100*t.Errors/t.Logs
    t['Warning %']=100*t.Warnings/t.Logs
    den=t.Requests.where(t.Requests.gt(0))
    t['HTTP 4xx %']=100*t.HTTP4xx/den
    t['HTTP 5xx %']=100*t.HTTP5xx/den
    return t.sort_values('Logs',ascending=False)


def numeric_stats(df):
    rows=[]
    for key,description in METRICS.items():
        s=df['_m_'+key].dropna()
        if s.empty: continue
        rows.append([description,len(s),s.mean(),s.min(),s.max(),s.quantile(.5),s.quantile(.95),s.quantile(.99)])
    return pd.DataFrame(rows,columns=['Metric','Count','Mean','Min','Max','P50','P95','P99'])


def quality(df):
    gaps=0
    for _,g in df.groupby('source_file'):
        lines=g['_line'].dropna().sort_values().drop_duplicates()
        # Include missing line numbers before first retained record, like exploration report.
        if len(lines): gaps+=max(0,int(lines.iloc[0])-1)+int((lines.diff().dropna()-1).clip(lower=0).sum())
    return {'Duplicate log IDs (extra rows)':int(df.log_id.duplicated().sum()),'Invalid source timestamps':int(df['_local'].isna().sum()),'Invalid JSON rows':int(df['_bad_json'].sum()),'Invalid source line numbers':int((df['_line'].isna()|df['_line'].lt(1)|df['_line'].mod(1).ne(0)).sum()),'Observed source-line gaps':gaps}


def fmt_rate(n,d):
    return f'{100*n/d:.4f}%' if d else 'N/A'


def plot(fig,height=340):
    fig.update_layout(template='plotly_dark',height=height,margin=dict(l=10,r=10,t=35,b=10),paper_bgcolor='rgba(0,0,0,0)',plot_bgcolor='rgba(15,23,42,.35)',legend_title_text='')
    st.plotly_chart(fig,use_container_width=True)


def bar(t,x,y,color=None,log=False,height=350):
    if t.empty: st.info('No matching measurements.'); return
    fig=px.bar(t,x=x,y=y,color=color,orientation='h',color_discrete_sequence=COLORS,color_discrete_map=LEVEL_COLORS,log_x=log)
    fig.update_yaxes(autorange='reversed')
    plot(fig,height)


def table(t):
    st.dataframe(t,hide_index=True,use_container_width=True)


def bucket(df,interval):
    t=df[df['_time'].notna()].copy()
    t['_window']=t['_time'].dt.floor(interval)
    return t


def timeline(df,interval):
    b=bucket(df,interval)
    return b.groupby('_window').agg(Logs=('log_id','size'),Errors=('_error','sum'),Warnings=('_warning','sum'),Requests=('_http','sum'),HTTP4xx=('_4xx','sum'),HTTP5xx=('_5xx','sum')).reset_index()


def evidence(df,key='ev'):
    if df.empty: st.info('No matching records.'); return
    page_size=25
    pages=(len(df)-1)//page_size+1
    page=st.number_input('Page',1,pages,1,key=key+'_page')
    subset=df.iloc[(page-1)*page_size:page*page_size]
    st.caption(f'{len(df):,} matching records | page {page:,} of {pages:,}')
    table(subset[['timestamp','service','component','level','_event','status_code','line_number','message']].rename(columns={'_event':'Event'}))
    ids=subset.index.tolist()
    chosen=st.selectbox('Inspect a record',ids,format_func=lambda i:f"{df.at[i,'source_file']}:{df.at[i,'line_number']} | {df.at[i,'level']} | {df.at[i,'component']}",key=key+'_row')
    r=df.loc[chosen]
    st.code(r.raw_log,language='text',wrap_lines=True)
    with st.expander('All 28 extracted fields',expanded=True):
        table(pd.DataFrame({'Field':SCHEMA,'Value':[r[f] if r[f] else '(missing)' for f in SCHEMA]}))
    for col in ['attributes','resource_ids']:
        with st.expander(col+' — structured JSON'):
            v=parse_json(r[col],dict if col=='attributes' else list)
            if v is None: st.text(r[col] or '(missing)')
            else: st.json(v)
    st.download_button('Download this record as JSON',json.dumps({f:r[f] for f in SCHEMA},indent=2),file_name='log_evidence.json',mime='application/json',key=key+'_download')


def main():
    st.set_page_config(page_title='LogPulse | Dataset Intelligence',page_icon='📊',layout='wide')
    st.markdown('''<style>
    .stApp {background: radial-gradient(ellipse at top right,#152944 0%,#0a1220 48%);color:#e2e8f0;}
    [data-testid="stSidebar"] {background:#101b2c;}
    [data-testid="stMetric"] {background:#111f32;border:1px solid #26394f;border-radius:12px;padding:14px;}
    [data-testid="stMetricValue"] {color:#e2f5ff;font-size:1.75rem;}
    .block-container {padding-top:2rem;max-width:1500px;}
    .hero {border:1px solid #2b4057;border-radius:16px;padding:22px 26px;background:linear-gradient(110deg,#11233b,#112d3c);margin-bottom:16px;}
    .hero h1 {margin:4px 0 6px;color:#ecf8ff;font-size:2.1rem;}
    .hero p {margin:0;color:#aec5dc;} .eyebrow {color:#5eead4;font-size:.75rem;letter-spacing:.14em;font-weight:700;}
    </style><div class="hero"><div class="eyebrow">LOGPULSE / PREDICTIVE INCIDENT INTELLIGENCE</div><h1>Dataset Intelligence</h1><p>Milestone 01 · Explore the unified log layer, quantify behaviour and inspect evidence.</p></div>''',unsafe_allow_html=True)
    st.sidebar.title('LogPulse / Explorer')
    st.sidebar.caption('Load a parsed 28-column CSV — not the raw .log file.')
    candidates=[p for p in [Path('data/processed/openstack.csv'),Path('processed/openstack.csv'),Path('openstack.csv'),Path('openstack(1).csv')] if p.exists()]
    args=sys.argv[1:]
    default=args[0] if args else str(candidates[0]) if candidates else ''
    path=st.sidebar.text_input('Local CSV path',value=default,placeholder='data/processed/openstack.csv')
    upload=st.sidebar.file_uploader('Or upload a parsed CSV',type=['csv'])
    if not upload and not path:
        st.info('Select a CSV in the sidebar to begin. Run logpulse_parse.py first if needed.'); return
    try:
        if upload: data=load_upload(upload.getvalue()); filename=upload.name
        else:
            p=Path(path).expanduser().resolve(); stat=p.stat()
            data=load_path(str(p),stat.st_mtime_ns,stat.st_size); filename=p.name
    except Exception as exc:
        st.error(f'Unable to load CSV: {exc}'); return
    groups=data[['dataset','run_id']].drop_duplicates().itertuples(index=False,name=None)
    group=st.sidebar.selectbox('Dataset / run',list(groups),format_func=lambda g:' / '.join(g))
    base=data[data.dataset.eq(group[0])&data.run_id.eq(group[1])].copy()
    if base['_utc'].notna().all(): base['_time']=base['_utc']; clock='UTC'
    else: base['_time']=base['_local']; clock='Source timestamp (timezone not verified)'
    st.sidebar.markdown('### Filters')
    services=st.sidebar.multiselect('Services (empty = all)',sorted(base.service.unique()))
    f=base[base.service.isin(services)] if services else base
    comps=st.sidebar.multiselect('Components (empty = all)',sorted(f.component.unique()))
    if comps: f=f[f.component.isin(comps)]
    levels=st.sidebar.multiselect('Severity (empty = all)',sorted(base.level.unique()))
    if levels: f=f[f.level.isin(levels)]
    events=st.sidebar.multiselect('Event categories (empty = all)',sorted(base['_event'].unique()))
    if events: f=f[f['_event'].isin(events)]
    st.sidebar.caption(clock)
    low=st.sidebar.text_input('From (ISO time, optional)',placeholder='2017-05-16T03:00:00')
    high=st.sidebar.text_input('To (ISO time, optional)',placeholder='2017-05-16T04:00:00')
    try:
        if low: f=f[f['_time']>=pd.Timestamp(low)]
        if high: f=f[f['_time']<=pd.Timestamp(high)]
    except (ValueError,TypeError): st.error('Enter a valid timezone-free ISO date/time in the selected clock basis.'); return
    interval=st.sidebar.selectbox('Trend window',['1min','5min','15min','1h','1D'],index=1)
    view=st.sidebar.radio('Navigate',['Overview','Schema & quality','Services & components','Events & patterns','HTTP & performance','Resources & identifiers','Log explorer','Milestone report'])
    st.caption(f'{filename}  |  {group[0]} / {group[1]}  |  {len(f):,} of {len(base):,} logs  |  {clock}')
    if f.empty: st.warning('No records match the filters. Clear or widen them.'); return
    n=len(f); req=int(f['_http'].sum()); errors=int(f['_error'].sum()); warns=int(f['_warning'].sum())
    if view=='Overview':
        cols=st.columns(5)
        for c,(label,value) in zip(cols,[('Log records',f'{n:,}'),('Services',str(f.service.nunique())),('Components',str(f.component.nunique())),('Error / critical',fmt_rate(errors,n)),('HTTP requests',f'{req:,}')]): c.metric(label,value)
        a,b,c=st.columns(3)
        a.metric('Warnings',f'{warns:,}'); b.metric('HTTP 5xx rate',fmt_rate(int(f['_5xx'].sum()),req)); c.metric('Schema fields',str(len(SCHEMA)))
        valid=f['_time'].dropna()
        if not valid.empty: st.caption(f'Observed range: {valid.min()} to {valid.max()} · Duration: {valid.max()-valid.min()}')
        st.subheader('Log activity over time')
        t=timeline(f,interval)
        if not t.empty:
            plot(px.line(t,x='_window',y='Logs',markers=True,labels={'_window':'Window start'},color_discrete_sequence=COLORS))
            plot(px.line(t,x='_window',y=['Errors','Warnings'],markers=True,labels={'_window':'Window start','value':'Log records','variable':'Signal'},color_discrete_sequence=['#f87171','#fbbf24']))
        else: st.info('No valid timestamps for trend charts.')
        st.caption('Observed windows only; gaps are not treated as zero traffic. ERROR/CRITICAL counts are records, not unique incidents.')
        a,b=st.columns(2)
        with a:
            st.subheader('Service distribution'); bar(count_table(f.service,'Service'),'Logs','Service')
        with b:
            st.subheader('Severity distribution'); t=count_table(f.level,'Severity'); plot(px.bar(t,x='Severity',y='Logs',color='Severity',log_y=True,color_discrete_map=LEVEL_COLORS))
        st.subheader('Key event categories'); bar(count_table(f['_event'],'Event'),'Logs','Event',height=400)
    elif view=='Schema & quality':
        st.subheader('Unified intermediate layer — 28 fields')
        st.code(FORMATS.get(group[0],'Unknown raw format'),language='text')
        st.code(f.iloc[0].raw_log,language='text',wrap_lines=True)
        t=coverage(f); plot(px.bar(t,x='Coverage %',y='Field',color='Group',orientation='h',range_x=[0,100],color_discrete_sequence=COLORS).update_yaxes(autorange='reversed'),720)
        table(t.round(3)); st.caption('Empty strings, null, [] and {} count as missing/empty. Optional fields are intentionally sparse; do not impute zero.')
        st.subheader('Data quality — full selected run (not filtered)')
        table(pd.DataFrame(quality(base).items(),columns=['Check','Count']))
        st.caption('Source-line gaps are not verified parser rejects; consult the parser profile. UTC may be unavailable. Labels are for evaluation only.')
        st.subheader('Ground truth availability'); table(count_table(f.ground_truth.replace('','Unlabeled'),'Label'))
        if f.label_code.ne('').any(): table(count_table(f.label_code,'Original label code'))
        st.subheader('Source files'); table(count_table(f.source_file,'Source file'))
        st.subheader('Original severity'); table(count_table(f.level_raw,'Raw severity'))
    elif view=='Services & components':
        st.subheader('Service health signals'); t=summary(f,['service']); table(t.round(4))
        plot(px.bar(t,x='service',y=['Errors','Warnings'],barmode='group',labels={'value':'Log records','variable':'Severity'},color_discrete_sequence=['#f87171','#fbbf24']))
        st.subheader('Component distribution'); t=summary(f,['service','component']); table(t.round(4))
        t=t.head(30).copy(); t['Component']=t.service+' / '+t.component; bar(t,'Logs','Component',height=max(350,min(850,26*len(t)+100)))
        b=bucket(f,interval)
        if not b.empty: plot(px.line(b.groupby(['_window','service']).size().reset_index(name='Logs'),x='_window',y='Logs',color='service',labels={'_window':'Window start'},color_discrete_sequence=COLORS))
        st.caption('Log error rates use all logs; HTTP rates use requests only. N/A means no requests.')
    elif view=='Events & patterns':
        st.subheader('Semantic event categories'); t=count_table(f['_event'],'Event'); bar(t,'Logs','Event',height=430); table(t)
        st.caption('First-match, mutually exclusive heuristic categories; not confirmed anomalies.')
        st.subheader('Frequent masked event patterns'); top=st.slider('Number of patterns',5,50,20)
        patterns=f.groupby(['service','component','_pattern']).agg(Count=('log_id','size'),Example_line=('line_number','first')).reset_index().sort_values('Count',ascending=False)
        st.metric('Distinct masked patterns',f'{len(patterns):,}')
        table(patterns.head(top).rename(columns={'_pattern':'Masked pattern'}))
        st.caption('Regex-masked patterns are preliminary previews, not Drain3 clusters.')
        cat=st.selectbox('Inspect event category',t.Event.tolist()); evidence(f[f['_event'].eq(cat)],'event')
    elif view=='HTTP & performance':
        st.subheader('Numerical metric statistics'); t=numeric_stats(f); table(t.round(4)) if not t.empty else st.info('No numerical measurements in this selection.')
        st.caption('Exact percentiles over valid selected measurements; the exploration report uses sampling for metrics above 10,000 observations.')
        if req:
            h=f[f['_http']]; a,b,c,d=st.columns(4)
            a.metric('HTTP requests',f'{req:,}'); b.metric('4xx rate',fmt_rate(int(h['_4xx'].sum()),req)); c.metric('5xx rate',fmt_rate(int(h['_5xx'].sum()),req)); d.metric('P95 latency',f"{h['_m_latency_ms'].quantile(.95):.2f} ms" if h['_m_latency_ms'].notna().any() else 'N/A')
            a,b=st.columns(2)
            with a: st.subheader('HTTP status'); bar(count_table(h.status_code,'Status'),'Logs','Status',log=True)
            with b: st.subheader('HTTP methods'); bar(count_table(h.http_method,'Method'),'Logs','Method')
            st.subheader('HTTP failure rate over time'); t=timeline(h,interval); den=t.Requests.where(t.Requests.gt(0)); t['4xx %']=100*t.HTTP4xx/den; t['5xx %']=100*t.HTTP5xx/den
            if not t.empty: plot(px.line(t,x='_window',y=['4xx %','5xx %'],markers=True,labels={'_window':'Window start','value':'HTTP rate (%)'},color_discrete_sequence=['#fbbf24','#f87171']))
            with st.expander('Top HTTP endpoint patterns'): table(count_table(h['_pattern'],'Masked endpoint').head(30))
        else: st.info('No HTTP requests in the selection; HTTP rates are unavailable.')
        keys=[k for k in ['latency_ms','response_bytes','operation_duration_ms','block_size_bytes'] if f['_m_'+k].notna().any()]
        if keys:
            key=st.selectbox('Explore metric',keys,format_func=lambda k:METRICS[k]); col='_m_'+key; m=f[f[col].notna()]; plot(px.histogram(m,x=col,nbins=50,labels={col:METRICS[key]},color_discrete_sequence=COLORS))
            t=bucket(m,interval).groupby('_window')[col].agg(Mean='mean',P50='median',P95=lambda s:s.quantile(.95),P99=lambda s:s.quantile(.99)).reset_index()
            if not t.empty: plot(px.line(t,x='_window',y=['Mean','P50','P95','P99'],labels={'_window':'Window start','value':METRICS[key]},color_discrete_sequence=COLORS))
    elif view=='Resources & identifiers':
        st.subheader('Resource accounting and correlation fields')
        st.caption('Allocated/accounted resources are not measured utilization; allocations may exceed physical capacity.')
        for physical,used in [('physical_ram_mb','used_ram_mb'),('physical_disk_gb','used_disk_gb'),('total_vcpus','used_vcpus')]:
            pc,uc='_m_'+physical,'_m_'+used
            r=f[f[pc].notna()|f[uc].notna()]
            if r.empty: continue
            st.markdown('**'+METRICS[physical]+' / '+METRICS[used]+'**')
            b=bucket(r,interval)
            if not b.empty:
                b['Host']=b.host.replace('','(unknown)'); t=b.groupby(['_window','Host'])[[pc,uc]].mean().reset_index().rename(columns={pc:'Physical / total',uc:'Accounted / allocated'})
                plot(px.line(t,x='_window',y=['Physical / total','Accounted / allocated'],facet_col='Host' if t.Host.nunique()<=4 else None,color_discrete_sequence=COLORS,labels={'_window':'Window start','value':METRICS[physical]})) if t.Host.nunique()<=4 else table(t)
        if not any(f['_m_'+k].notna().any() for k in ['physical_ram_mb','physical_disk_gb','total_vcpus','used_ram_mb','used_disk_gb','used_vcpus']): st.info('No resource allocation snapshots in this selection.')
        for field in ['host','execution_id','request_id','origin_log']:
            st.markdown('**'+field+'**'); t=count_table(f[field],field); st.caption(f'{len(t):,} distinct nonempty values'); table(t.head(20))
        ids=f.resource_ids.map(lambda s:parse_json(s,list) or []).explode().dropna().astype(str)
        st.markdown('**Resource IDs**'); table(count_table(ids,'Resource ID').head(30))
        st.markdown('**Attribute keys**'); attrs=f.attributes.map(lambda s:list((parse_json(s,dict) or {}).keys())).explode().dropna(); table(count_table(attrs,'Attribute').head(100))
    elif view=='Log explorer':
        st.subheader('Search and inspect original evidence')
        query=st.text_input('Search messages, raw logs, IDs, host or source file (literal match)')
        r=f
        if query:
            mask=pd.Series(False,index=r.index)
            for col in ['raw_log','log_id','request_id','resource_ids','execution_id','host','source_file','line_number']:
                mask|=r[col].str.contains(query,case=False,regex=False,na=False)
            r=r[mask]
        mode=st.selectbox('Evidence focus',['All records','ERROR / CRITICAL','Warnings','HTTP 5xx','HTTP 4xx'])
        col={'ERROR / CRITICAL':'_error','Warnings':'_warning','HTTP 5xx':'_5xx','HTTP 4xx':'_4xx'}.get(mode)
        if col: r=r[r[col]]
        if st.checkbox('Newest first',value=True): r=r.sort_values('_time',ascending=False)
        evidence(r,'search')
    else:
        st.subheader('Milestone 1 exploration report')
        st.markdown('**Architecture:** Raw logs → dataset-specific parser → unified 28-column schema → metrics and event exploration → feature engineering → anomaly detection → evidence retrieval.')
        st.write('This dashboard covers the exploration stage. It does not train models, predict incidents or count distinct failures.')
        report=st.file_uploader('Optional: view your generated .exploration.md report',type=['md'],key='report')
        if report: st.markdown(report.getvalue().decode('utf-8',errors='replace'),unsafe_allow_html=False)
        st.markdown('**Export current selection**')
        st.download_button('Download field coverage CSV',coverage(f).to_csv(index=False),'field_coverage.csv','text/csv')
        st.download_button('Download metric summary CSV',numeric_stats(f).to_csv(index=False),'metrics.csv','text/csv')
        st.download_button('Download service summary CSV',summary(f,['service']).to_csv(index=False),'services.csv','text/csv')
        st.caption('Exported summaries reflect the active filters; the optional uploaded report is shown as originally generated.')
    st.divider(); st.caption('LogPulse • Milestone 1 | Dataset/run isolation • No fabricated values • Evidence preserved')

if __name__=='__main__':
    main()
