from qa_cycle_ledger import metrics, validate_record
"""Synthetic, explicit controls; no real service or weather assertions."""
import json
from copy import deepcopy
T=1798401600  # exact UTC slot; arbitrary fixture
P='radar-fixture'
plan={P:{'kind':'observation','freshness':'valid_at','max_age':600,
         'api_every':300,'ui_every':300,'grace':300,'publish_sla':900}}
def make(slot,stage,status,at,ev,attempt=0,recorded=None,product=P):
    origin={'source':'source_audit','import':'producer','publication':'independent_manifest',
            'api':'independent_api','ui':'independent_browser','heartbeat':'independent_monitor'}[stage]
    return {'schema':1,'product':'__monitor__' if stage=='heartbeat' else product,
            'slot':slot,'attempt':attempt,'observed_at':at,'recorded_at':at if recorded is None else recorded,
            'stage':stage,'origin':origin,'status':status,'evidence':{'proof':'synthetic-fixture',**ev}}
src={'source_id':'synthetic:radar:one','valid_at':T,'run_at':None}
art={'ref':'a'*40,'sha256':'b'*64}
def source(slot,status,attempt=0):
    return make(slot,'source',status,slot+10,{'source':src} if status in ('new','unchanged') else {'reason':'synthetic-outage'},attempt)
def imp(slot,at):
    return make(slot,'import','success',at,{'source':src,'completed_at':at})
def pub(slot,at=None,g=T+22,p=T+25,attempt=0):
    return make(slot,'publication','validated',slot+30 if at is None else at,
                {'source':src,'artifact':art,'generated_at':g,'published_at':p},attempt)
def api(slot,stale=False,attempt=0):
    return make(slot,'api','validated',slot+40,{'source':src,'artifact':art,'http_status':200,
                'schema_ok':True,'stale_marked':stale},attempt)
def ui(slot,stale=False):
    return make(slot,'ui','validated',slot+45,{'source':src,'artifact':art,'build_sha256':'c'*64,
                'rendered':True,'stale_marked':stale})
def heart(slot):
    return make(slot,'heartbeat','alive',slot+5,{})
rows=[heart(T),source(T,'new'),imp(T,T+20),pub(T),api(T),ui(T),
      heart(T+300),source(T+300,'unchanged'),pub(T+300),
      make(T+300,'api','failed',T+315,{'reason':'synthetic-timeout'}),api(T+300,attempt=1),ui(T+300),
      source(T+600,'external_unavailable'),pub(T+600),api(T+600),ui(T+600,stale=True),
      pub(T+900,at=T+1201)]
r=metrics(plan,rows,T,T+1200)
m=r['metrics']
def expect(name,successful,expected):
    assert (m[name]['successful'],m[name]['expected'])==(successful,expected),(name,m[name])
expect('monitor_heartbeat',2,4)
expect('source_checked',3,4)
expect('source_available',2,4)
expect('manifest_verified',3,4)
expect('product_delivery',2,4)
expect('api_response_valid',3,4)
expect('api_current_matching_product',2,4)
expect('api_stale_label_correct',2,4)
expect('sampled_end_to_end',2,4)
expect('all_product_cycle',2,4)
expect('unique_new_source_publication_sla',1,1)
assert r['observed_issues']['attempt_failed']==1
assert r['observed_issues']['api_unmarked_stale']==1
assert r['observed_issues'].get('ui_unmarked_stale',0)==0
assert len(r['recovered_same_slot'])==1 and r['recovered_same_slot'][0]['stage']=='api'
assert m['manifest_verified']['outcomes']['late']==1
assert r['last_verified'][P]['api']['source']==src
assert r['last_verified'][P]['api']['age_at_end']==1200
assert json.loads(json.dumps(r))['window']['slots']==4
# Identical duplicate is idempotent; contradiction rejected.
assert metrics(plan,rows+[rows[0]],T,T+1200)==r
def rejected(row):
    try: metrics(plan,rows+[row],T,T+1200)
    except ValueError: pass
    else: raise AssertionError('Expected validation failure')
bad=deepcopy(rows[0]);bad['evidence']['proof']='conflict';rejected(bad)
bad=deepcopy(rows[1]);bad['origin']='independent_browser';rejected(bad)
bad=deepcopy(rows[1]);bad['evidence']['source']['valid_at']=T+1000;rejected(bad)
bad=deepcopy(rows[4]);bad['evidence']['http_status']=503;rejected(bad)
bad=deepcopy(rows[5]);bad['evidence']['artifact']['sha256']='abc';rejected(bad)
bad=deepcopy(rows[3]);bad['evidence']['published_at']=T+21;rejected(bad)
# Empty monitor/product ledger never defaults to 100%; zero conditional
# publication opportunities are explicitly null, not successful.
empty=metrics(plan,[],T,T+1200)['metrics']
assert empty['all_product_cycle']['outcomes']['missing']==4
assert empty['api_response_valid']['successful']==0
assert empty['unique_new_source_publication_sla']['expected']==0
assert empty['unique_new_source_publication_sla']['success_fraction'] is None
# A repeated same source does not double-count a model import. Distinct SLA
# allows delayed work, even though strict 5-min full-cycle evidence wasn't met.
slower={P:{**plan[P],'max_age':3600,'publish_sla':900}}
delayed=[source(T,'new'),source(T+300,'new'),imp(T+600,T+650),
         pub(T+600,at=T+700,g=T+660,p=T+680)]
d=metrics(slower,delayed,T,T+1200)
b=d['metrics']['unique_new_source_publication_sla']
assert b['expected']==b['successful']==1
assert d['source_publication_obligations'][0]['published_lag_seconds']==670
assert d['metrics']['all_product_cycle']['successful']==0
pending=metrics(slower,delayed[:2],T,T+600)['metrics']['unique_new_source_publication_sla']
assert pending['expected']==1 and pending['outcomes']['pending']==1 and pending['successful']==0
# null SLA is explicit unknown instead of guessing allowed delay.
unknown=metrics({P:{**slower[P],'publish_sla':None}},delayed,T,T+1200)['metrics']['unique_new_source_publication_sla']
assert unknown['outcomes']['unknown']==1
print('PASS: independent UTC opportunity denominator, known outage vs checked, immutable proof, stale label, retry, monitor gap, no duplicates, late and pending source SLA')

# No actual publish timestamp means the manifest exists, but delivery remains
# unknown, and a mismatched rendered artifact cannot pass consumer checks.
no_pub=[heart(T),source(T,'unchanged'),pub(T,p=None),api(T),ui(T)]
x=metrics(plan,no_pub,T,T+300)['metrics']
assert x['manifest_verified']['successful']==1 and x['product_delivery']['outcomes']['unknown']==1
wrong_ui=ui(T);wrong_ui['evidence']['artifact']={'ref':'d'*40,'sha256':'e'*64}
x=metrics(plan,[heart(T),source(T,'unchanged'),pub(T),api(T),wrong_ui],T,T+300)['metrics']
assert x['ui_current_matching_product']['outcomes']['failed']==1 and x['all_product_cycle']['successful']==0
# A source first seen in prior cohort must not create another import obligation.
prior=metrics(slower,delayed,T+300,T+1200)['metrics']['unique_new_source_publication_sla']
assert prior['expected']==0
# Forecast validity may be future, but the freshness clock is run time.
forecast={P:{**plan[P],'kind':'forecast','freshness':'run_at'}}
future=source(T,'new');future['evidence']['source']={'source_id':'model-run-lead','valid_at':T+3600,'run_at':T}
validate_record(future,forecast)
try: validate_record(future,plan)
except ValueError: pass
else: raise AssertionError('Future observation accepted')
print('PASS: missing publication time, wrong UI artifact, prior source cohort, forecast/observed distinction')

# Model-backed analysis is neither direct station observation nor forecast:
# valid time must not be in the future, but the model run is explicitly known.
analysis={P:{**plan[P],'kind':'analysis'}}
analysis_row=source(T,'new');analysis_row['evidence']['source']={'source_id':'ruc-analysis','valid_at':T,'run_at':T}
validate_record(analysis_row,analysis)
for v in ({**analysis_row['evidence']['source'],'run_at':None},
          {**analysis_row['evidence']['source'],'valid_at':T+3600}):
    bad=deepcopy(analysis_row);bad['evidence']['source']=v
    try: validate_record(bad,analysis)
    except ValueError: pass
    else: raise AssertionError('Invalid model analysis accepted')
print('PASS: model analysis provenance separate from direct observation/forecast')
