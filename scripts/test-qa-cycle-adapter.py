"""Read-only replay of selected ACTUAL job excerpts plus synthetic slot controls."""
import json
from copy import deepcopy
from qa_cycle_adapter import extract, retrospective_summary, correlate, duplicate_ticks, ledger_record, ts
from qa_cycle_ledger import metrics
from pathlib import Path
import hashlib
fixture_bytes=(Path(__file__).parent/'fixtures'/'qa-cycle-real-20261227.json').read_bytes()
assert hashlib.sha256(fixture_bytes).hexdigest()=='a2c5f6654ad4c02b784f726d9dba44b8ce4df1f5bb4ee23089d1d14f4d9bc279'
fixture=json.loads(fixture_bytes)
facts=[extract(r,fixture['artifacts']) for r in fixture['runs']]
summary=retrospective_summary(facts)
assert summary=={'producer_runs':7,'ry_validated_nominal':2,'history_output':2,'ruc_no_new_complete':2,
                 'ruc_new_output':1,'actual_push_events':6,'independent_later_artifact_observations':6,
                 'exact_dispatch_associations':0,'exact_input_lineage':0,
                 'contemporaneous_api_proofs':0,'contemporaneous_ui_proofs':0},summary
assert facts[0]['observed_source']['valid_at']=='2026-12-27T20:10:00+00:00'
assert facts[0]['artifacts'][0]['sha256']=='168b2032a32ad9fc41cfba46856c06e4094727979892e3ff0fe8c31df02d3f02'
assert facts[1]['artifacts'][0]['interval_count']==39
assert facts[4]['artifacts'][0]['interval_count']==40
assert facts[-1]['observed_source']['valid_at']=='2026-12-27T20:00:00+00:00'
assert len(facts[-1]['optional_missing'])==2 # only actual ingest, not fixture tests in job
assert all(x['dispatch']['verified_slot'] is None for x in facts)
base=int(ts('2026-12-27T20:10:00Z'))
plan={p:{'kind':'analysis' if p=='mobile-live-data' else 'observation','freshness':'valid_at','max_age':600,'api_every':300,
         'ui_every':3600,'grace':300,'publish_sla':None} for p in ('mobile-radar-ry','mobile-radar-history','mobile-live-data')}
# Plan scope here is three sample products and two UTC cycles. This shows
# unmeasured strict evidence, NOT measured operational failure/availability.
m=metrics(plan,[],base,base+600)['metrics']
assert m['source_checked']['expected']==6 and m['source_checked']['outcomes']['missing']==6
assert m['all_product_cycle']['expected']==2 and m['all_product_cycle']['outcomes']['missing']==2
assert m['monitor_heartbeat']['expected']==2 and m['monitor_heartbeat']['outcomes']['missing']==2
assert m['sampled_end_to_end']['expected']==0 and m['sampled_end_to_end']['success_fraction'] is None
print('PASS: 7 genuine historical jobs, 6 logged push confirmations matched to later immutable artifacts, no false slot/source/UI proof')

# Synthetic controls for prospective optional-slot schema, not actual Worker records.
r=deepcopy(fixture['runs'][0]);s='2026-12-27T20:10:00Z';tick='weather-pipeline-v1/'+s+'/'+r['workflow']
context={'schema':1,'event':'qa_dispatch_context','run_id':r['run'],'run_attempt':1,'workflow':r['workflow'],
         'head_sha':r['head_sha'],'slot_utc':s,'tick_id':tick}
worker={'schema':1,'event':'weather-pipeline-dispatch','workflow':r['workflow'],'slot_utc':s,'tick_id':tick,
        'result':'dispatched','accepted_at':'2026-12-27T20:10:48Z'}
legacy={**context,'slot_utc':None,'tick_id':None}
assert correlate(r,legacy,worker)['verified_slot'] is None
assert correlate(r,context)['status']=='slot-claimed-worker-proof-missing'
c=correlate(r,context,worker);assert c['verified_slot']==s and c['status']=='verified'
late=correlate(r,context,{**worker,'accepted_at':'2026-12-27T20:15:01Z'})
assert late['verified_slot']==s and late['status']=='late-dispatch'
def rejected(call):
    try:call()
    except ValueError:pass
    else:raise AssertionError('Expected validation failure')
rejected(lambda:correlate(r,{**context,'slot_utc':'2026-12-27T20:11:00Z'},worker))
rejected(lambda:correlate(r,{**context,'tick_id':None},worker))
rejected(lambda:correlate(r,context,{**worker,'workflow':'mobile-live.yml'}))
rejected(lambda:correlate(r,context,{**worker,'result':'already_running'}))
assert duplicate_ticks([(r,c),(r,c)])==[]
assert len(duplicate_ticks([(r,c),({**r,'run':r['run']+1},c)]))==1
# Exact future event with input digest is prospective synthetic test only.
ev={'stage':'source','status':'new','product':'mobile-radar-ry','run_id':r['run'],'run_attempt':1,
    'observed_at':'2026-12-27T20:10:50Z','slot_utc':s,'tick_id':tick,
    'source':{'source_id':'synthetic exact provider identity','valid_at':base,'run_at':None},
    'identity_strength':'exact-input'}
assert ledger_record(r,correlate(r),ev,'2026-12-27T20:10:55Z','synthetic') is None
rec=ledger_record(r,c,ev,'2026-12-27T20:10:55Z','synthetic')
assert rec['slot']==base and rec['status']=='new'
nominal=ledger_record(r,c,{**ev,'identity_strength':'nominal-only'},'2026-12-27T20:10:55Z','synthetic')
assert nominal['status']=='unknown'
late_rec=ledger_record(r,c,ev,'2026-12-27T20:15:15Z','synthetic')
assert metrics(plan,[late_rec],base,base+300)['metrics']['source_checked']['outcomes']['late']==1
rejected(lambda:ledger_record(r,c,{**ev,'slot_utc':'2026-12-27T20:15:00Z'},'2026-12-27T20:10:55Z','synthetic'))
rejected(lambda:ledger_record(r,c,{**ev,'stage':'publication','status':'validated'},'2026-12-27T20:10:55Z','synthetic'))
# Ignore command echo and preserve unknown/no-new facts; no generic success claim.
bad=deepcopy(r);bad['log_excerpt']=['2026-12-27T20:10:50Z \x1b[36;1mRY scan 2026-12-27T20:10:00+00:00: 1 bytes\x1b[0m']
assert extract(bad,fixture['artifacts'])['observed_source'] is None
dup=deepcopy(r);dup['log_excerpt']+=dup['log_excerpt']
assert extract(r,fixture['artifacts'])==extract(dup,fixture['artifacts'])
print('PASS: legacy optional context, exact prospective correlation, duplicate/late/wrong slots, nominal identity unknown, no fake consumer proof')
