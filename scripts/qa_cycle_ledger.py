"""Pure WetterNah QA ledger validator and denominator calculator.

No fetch, scheduler, storage, deployment or forecast logic. A future adapter may
convert evidence from existing producer/coordinator, immutable manifests and
independent API/browser probes. Synthetic tests are not operational evidence.
All times are explicit UTC Unix seconds. A publication generation time is never
treated as a publish or source-check time. No weather values are fabricated.
"""
from collections import Counter
import re

SLOT = 300
STAGES = {
    'source': ({'new','unchanged','external_unavailable','unknown','failed'}, {'producer','source_audit'}),
    'import': ({'success','unknown','failed'}, {'producer'}),
    'publication': ({'validated','unknown','failed'}, {'independent_manifest'}),
    'api': ({'validated','unknown','failed'}, {'independent_api'}),
    'ui': ({'validated','unknown','failed'}, {'independent_browser'}),
    'heartbeat': ({'alive','unknown','failed'}, {'independent_monitor'}),
}
BUCKETS = ('pass','failed','external_unavailable','unknown','missing','late','pending')
SHA = re.compile(r'[0-9a-f]{64}')
REF = re.compile(r'[0-9a-f]{40,64}')

def integer(x):
    return type(x) is int and x >= 0

def need(ok, what):
    if not ok: raise ValueError(what)

def validate_plan(plan):
    need(plan and isinstance(plan,dict),'Expected a nonempty registry')
    for product,p in plan.items():
        need(product and product!='__monitor__' and isinstance(p,dict),'Invalid product')
        need(p.get('kind') in ('observation','analysis','forecast'),'Invalid product kind')
        need(p.get('freshness') in ('valid_at','run_at'),'Invalid freshness basis')
        need((p['kind']=='forecast')==(p['freshness']=='run_at'),'Forecast age is initialization age, observation age is validity')
        need(integer(p.get('max_age')) and p['max_age']>0,'Missing age contract')
        for k in ('api_every','ui_every'):
            need(integer(p.get(k)) and p[k]>=SLOT and p[k]%SLOT==0,'Invalid probe cadence')
        need(p['ui_every']%p['api_every']==0,'UI sample needs coincident API check')
        need(integer(p.get('grace')) and 0<p['grace']<=SLOT,'Invalid source/check grace')
        need('publish_sla' in p and (p.get('publish_sla') is None or integer(p['publish_sla']) and p['publish_sla']>0),
             'Unknown SLA must remain null; configured SLA must be positive')
    return plan

def identity(v):
    # Source identity must be supported by original provider metadata, not
    # inferred from a green job or a similarly named model.
    need(isinstance(v,dict) and {'source_id','valid_at','run_at'}<=v.keys(),'Missing source identity')
    need(isinstance(v['source_id'],str) and bool(v['source_id']),'Missing exact source id')
    need(integer(v['valid_at']) and (v['run_at'] is None or integer(v['run_at'])),'Bad source times')
    if v['run_at'] is not None: need(v['run_at']<=v['valid_at'],'Run after validity')
    return (v['source_id'],v['valid_at'],v['run_at'])

def artifact(v):
    need(isinstance(v,dict) and isinstance(v.get('ref'),str) and REF.fullmatch(v['ref']),'Missing immutable ref')
    need(isinstance(v.get('sha256'),str) and SHA.fullmatch(v['sha256']),'Missing artifact SHA256')
    return (v['ref'],v['sha256'])

def validate_record(r,plan):
    need(isinstance(r,dict) and r.get('schema')==1,'Unsupported QA record')
    st=r.get('stage'); need(st in STAGES,'Unknown QA stage')
    product=r.get('product')
    need((st=='heartbeat' and product=='__monitor__') or (st!='heartbeat' and product in plan),'Bad product/stage')
    p=None if st=='heartbeat' else plan[product]
    need(integer(r.get('slot')) and r['slot']%SLOT==0,'Cycle not aligned in UTC')
    need(integer(r.get('attempt')),'Bad attempt')
    need(integer(r.get('observed_at')) and integer(r.get('recorded_at')) and
         r['slot']<=r['observed_at']<=r['recorded_at'],'Bad observation/recording chronology')
    statuses,origins=STAGES[st]
    need(r.get('status') in statuses and r.get('origin') in origins,'Invalid status or provenance')
    ev=r.get('evidence')
    need(isinstance(ev,dict) and isinstance(ev.get('proof'),str) and bool(ev['proof']),
         'Every status (including failure) needs evidence reference')
    if st in ('api','ui'):
        cadence=p[st+'_every']
        need(r['slot']%cadence==0,'Unplanned probe slot; use separate release evidence')
    status=r['status']
    if status in ('unknown','failed','external_unavailable'):
        need(isinstance(ev.get('reason'),str) and bool(ev['reason']),'Missing reason')
        return r
    if st=='heartbeat':
        need(status=='alive','Bad heartbeat')
        return r
    v=ev.get('source')
    if st=='source' and status in ('new','unchanged') or st=='import' or st in ('publication','api','ui'):
        identity(v)
        if p['kind'] in ('observation','analysis'):
            need(v['valid_at']<=r['observed_at'],'Future observation/analysis cannot be IST')
            if p['kind']=='analysis':need(v['run_at'] is not None,'Missing model initialization for analysis')
        elif p['freshness']=='run_at':
            need(v['run_at'] is not None,'Missing initialization time')
        if v['run_at'] is not None: need(v['run_at']<=r['observed_at'],'Future run')
    if st=='import':
        need(integer(ev.get('completed_at')) and ev['completed_at']<=r['observed_at'],'Missing actual import completion')
    elif st=='publication':
        artifact(ev.get('artifact'))
        g=ev.get('generated_at'); pub=ev.get('published_at')
        need(integer(g) and g<=r['observed_at'],'Missing generation time')
        need(pub is None or integer(pub) and g<=pub<=r['observed_at'],'Bad real publication time')
    elif st=='api':
        artifact(ev.get('artifact'))
        need(type(ev.get('http_status')) is int and 200<=ev['http_status']<300 and ev.get('schema_ok') is True,
             'Validated API must be 2xx with passed schema')
        need(type(ev.get('stale_marked')) is bool,'Missing user stale state')
    elif st=='ui':
        artifact(ev.get('artifact'))
        need(isinstance(ev.get('build_sha256'),str) and SHA.fullmatch(ev['build_sha256']),
             'Must identify build actually used')
        need(ev.get('rendered') is True,'Must observe rendering/consumption')
        need(type(ev.get('stale_marked')) is bool,'Missing visible stale state')
    return r

def append_index(records,plan):
    idx={}
    for r in records:
        validate_record(r,plan)
        k=(r['product'],r['slot'],r['stage'],r['attempt'])
        if k in idx: need(idx[k]==r,'Conflicting evidence for same slot/stage/attempt')
        else: idx[k]=r
    return idx

def cell(groups, product, slot, stage, deadline):
    rows=groups.get((product,slot,stage),())
    timely=[r for r in rows if r['observed_at']<=deadline and r['recorded_at']<=deadline]
    if not timely:
        return ('late' if rows else 'missing',None)
    r=max(timely,key=lambda x:(x['observed_at'],x['recorded_at'],x['attempt']))
    status=r['status']
    if status in ('unknown','failed','external_unavailable'): return status,r
    return 'pass',r

def matched(a,b):
    if a is None or b is None: return False
    return identity(a['evidence']['source'])==identity(b['evidence']['source'])

def matched_artifact(a,b):
    return matched(a,b) and artifact(a['evidence']['artifact'])==artifact(b['evidence']['artifact'])

def is_current(r,p):
    v=r['evidence']['source'][p['freshness']]
    return v is not None and 0<=r['observed_at']-v<=p['max_age']

def required(*results):
    # One denominator outcome; other stage reason counters remain independent.
    for state in ('failed','external_unavailable','unknown','missing','late','pending'):
        if state in results: return state
    return 'pass'

def metrics(plan,records,start,end):
    validate_plan(plan)
    need(integer(start) and integer(end) and start%SLOT==0 and end%SLOT==0 and start<end,
         'Invalid independent [start,end) UTC plan')
    index=append_index(records,plan)
    groups={}
    for r in index.values(): groups.setdefault((r['product'],r['slot'],r['stage']),[]).append(r)
    counters=Counter(); points=[]; last={}; issues=Counter(); recovery=[]
    def add(name,outcome):
        need(outcome in BUCKETS,'Invalid metric state')
        counters[name,outcome]+=1
    # Last independently validated manifest is distinct from confirmed UI use.
    # Older evidence may be provided for continuity but is not in this window denominator.
    for r in sorted(index.values(),key=lambda x:(x['observed_at'],x['recorded_at'],x['attempt'])):
        if r['observed_at']>=end or r['recorded_at']>=end: continue
        if r['stage'] in ('publication','api','ui') and r['status']=='validated':
            v=r['evidence']['source']
            last.setdefault(r['product'],{})[r['stage']]={'source':v,'artifact':r['evidence']['artifact'],
                'last_verified_at':r['observed_at'],
                'generated_at':r['evidence'].get('generated_at'),
                'published_at':r['evidence'].get('published_at'),
                'stale_marked':r['evidence'].get('stale_marked'),
                'age_at_end':end-v[plan[r['product']]['freshness']]
                 if v[plan[r['product']]['freshness']] is not None else None}
    for slot in range(start,end,SLOT):
        h,_=cell(groups,'__monitor__',slot,'heartbeat',slot+SLOT)
        add('monitor_heartbeat',h)
        cycle_states=[h]
        for product,p in sorted(plan.items()):
            deadline=slot+p['grace']
            s,sr=cell(groups,product,slot,'source',deadline)
            add('source_checked','pass' if s=='external_unavailable' else s)
            add('source_available',s)
            m,mr=cell(groups,product,slot,'publication',deadline)
            add('manifest_verified',m)
            # Every product/slot is expected even with slower source publication.
            # 'unchanged' may satisfy the check, never the count of new publications.
            d=required(s,m)
            if d=='pass':
                if not matched(sr,mr) or not is_current(mr,p): d='failed'
                elif mr['evidence']['published_at'] is None: d='unknown'
                elif sr['status']=='new':
                    i,ir=cell(groups,product,slot,'import',deadline)
                    d=required(d,i)
                    if d=='pass':
                        # All four distinct milestones must agree; generated_at
                        # is not reconstructed from a Git commit or vice versa.
                        if (not matched(sr,ir) or not matched(ir,mr) or
                            not sr['observed_at']<=ir['evidence']['completed_at']<=mr['evidence']['published_at']):
                            d='failed'
            add('product_delivery',d)
            outcome=d
            api_due=slot%p['api_every']==0
            api_state='unknown'
            ar=None
            if api_due:
                a,ar=cell(groups,product,slot,'api',deadline)
                # Reachable valid API and meteorological/current data are different.
                add('api_response_valid',a)
                a_data=required(a,m)
                if a_data=='pass' and (not matched_artifact(mr,ar) or not is_current(ar,p)):
                    a_data='failed'
                label=a
                if label=='pass' and ar['evidence']['stale_marked']==is_current(ar,p):
                    issues['api_unmarked_stale' if not is_current(ar,p) else 'api_false_stale']+=1
                    label='failed'
                add('api_stale_label_correct',label)
                api_state=required(a_data,label)
                add('api_current_matching_product',api_state)
                outcome=required(outcome,api_state)
            ui_due=slot%p['ui_every']==0
            ui_state=None
            if ui_due:
                u,ur=cell(groups,product,slot,'ui',deadline)
                ui=required(u,m)
                if ui=='pass' and (not matched_artifact(mr,ur) or not is_current(ur,p) or
                                   ur['evidence']['stale_marked']==is_current(ur,p)): ui='failed'
                add('ui_current_matching_product',ui)
                ui_label=u
                if ui_label=='pass' and ur['evidence']['stale_marked']==is_current(ur,p):
                    issues['ui_unmarked_stale' if not is_current(ur,p) else 'ui_false_stale']+=1
                    ui_label='failed'
                add('ui_stale_label_correct',ui_label)
                ui_state=required(ui,ui_label)
                outcome=required(outcome,ui_state)
                # End-to-end evidence only on planned UI samples, not all five-minute
                # slots. When there is no coincident API check that chain is unknown.
                e2e=required(h,d,api_state,ui)
                add('sampled_end_to_end',e2e)
            add('product_cycle',required(h,outcome))
            cycle_states.append(outcome)
            points.append({'product':product,'slot':slot,'source':s,'manifest':m,'delivery':d,
                           'api_due':api_due,'ui_due':ui_due,'api_current':api_state if api_due else None,
                           'ui_current':ui_state,'cycle':required(h,outcome)})
        add('all_product_cycle',required(*cycle_states))
    # Unique newly observed source identities, not repeated polling votes.
    # This independent SLA cohort is distinct from strict five-minute
    # complete-chain slot scoring. Persist first-seen records across windows.
    first_seen={}; by_source={}
    for r in sorted(index.values(),key=lambda x:(x['observed_at'],x['recorded_at'],x['attempt'])):
        if r['observed_at']>=end or r['recorded_at']>=end: continue
        if r['stage']=='source' and r['status']=='new':
            first_seen.setdefault((r['product'],identity(r['evidence']['source'])),r)
        if ((r['stage']=='import' and r['status']=='success') or
            (r['stage']=='publication' and r['status']=='validated')):
            by_source.setdefault((r['product'],identity(r['evidence']['source'])),[]).append(r)
    obligations=[]
    for key,sr in first_seen.items():
        product,_=key
        first=sr['observed_at']
        if not start<=first<end: continue
        sla=plan[product]['publish_sla']
        candidates=by_source.get(key,())
        if sla is None:
            state='unknown'; deadline=None; lag=None
        else:
            deadline=first+sla
            valid_publications=[]
            for mr in candidates:
                if mr['stage']!='publication': continue
                pub=mr['evidence']['published_at']
                if pub is None: continue
                if any(ir['stage']=='import' and
                       first<=ir['evidence']['completed_at']<=pub
                       for ir in candidates):
                    valid_publications.append(mr)
            valid_publications.sort(key=lambda r:r['evidence']['published_at'])
            mr=valid_publications[0] if valid_publications else None
            lag=mr['evidence']['published_at']-first if mr else None
            if mr is not None:
                if mr['evidence']['published_at']>deadline: state='failed'
                elif mr['recorded_at']>deadline: state='late'
                else: state='pass'
            elif deadline>=end: state='pending'
            else: state='missing'
        add('unique_new_source_publication_sla',state)
        obligations.append({'product':product,'source':sr['evidence']['source'],
                           'first_seen_at':first,'deadline':deadline,'published_lag_seconds':lag,'state':state})
    # Failures and timely recovery are retained, not overwritten by later retries.
    for (product,slot,stage),rows in groups.items():
        if not start<=slot<end: continue
        deadline=slot+(SLOT if product=='__monitor__' else plan[product]['grace'])
        timely=[r for r in rows if r['observed_at']<=deadline and r['recorded_at']<=deadline]
        for r in rows:
            if r['status'] in ('failed','external_unavailable','unknown'):
                issues['attempt_'+r['status']]+=1
        state,winner=cell(groups,product,slot,stage,deadline)
        if state=='pass' and winner is not None and any(r['status']=='failed' and
                (r['observed_at'],r['recorded_at'],r['attempt'])<
                (winner['observed_at'],winner['recorded_at'],winner['attempt']) for r in timely):
            recovery.append({'product':product,'slot':slot,'stage':stage,
                             'recovered_at':winner['observed_at']})
    # Keep zero-opportunity metrics explicit; zero expected is not 100%.
    names=sorted({'monitor_heartbeat','source_checked','source_available','manifest_verified',
        'product_delivery','api_response_valid','api_stale_label_correct',
        'api_current_matching_product','ui_current_matching_product','ui_stale_label_correct',
        'sampled_end_to_end','product_cycle','all_product_cycle',
        'unique_new_source_publication_sla'}|{n for n,_ in counters})
    summary={}
    for n in names:
        b={v:counters[n,v] for v in BUCKETS}
        total=sum(b.values())
        summary[n]={'expected':total,'successful':b['pass'],'success_fraction':b['pass']/total if total else None,
                    'outcomes':b}
    return {'metrics':summary,'last_verified':last,'product_slots':points,
            'window':{'start':start,'end_exclusive':end,'slots':(end-start)//SLOT},
            'evidence_records':len(index),'observed_issues':dict(issues),'recovered_same_slot':recovery,
            'source_publication_obligations':obligations}
