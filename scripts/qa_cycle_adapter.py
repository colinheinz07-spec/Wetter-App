"""Read-only adapter for selected existing WetterNah producer evidence.

Historical log excerpts establish observed producer facts, not exact accepted
5-min slots. Optional future structured worker/workflow context must match on
both sides. No network, scheduler, storage, forecast or production actions.
"""
from datetime import datetime, timezone
import re
from collections import Counter

SLOT=300
WORKFLOWS={'ry':'mobile-radar.yml','history':'mobile-observations.yml','ruc':'mobile-live.yml'}
SHA=re.compile(r'[0-9a-f]{64}')
REF=re.compile(r'[0-9a-f]{40}')
TS=re.compile(r'^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z) (.*)$')
RY=re.compile(r'^RY scan (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00): (\d+) bytes$')
HISTORY=re.compile(r'^(\d+) nonoverlapping radar intervals (\d+) bytes$')
RUC=re.compile(r'^Published (\d+) native tiles for (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00)$')
PUSH=re.compile(r'^\s*\+ ([0-9a-f]{7,40})\.\.\.([0-9a-f]{7,40})\s+([0-9a-f]{40}|HEAD) -> (mobile-radar-ry|mobile-radar-history|mobile-live-data|mobile-live-history) \(forced update\)$')

def require(ok,why):
    if not ok: raise ValueError(why)
def ts(value):
    require(isinstance(value,str),'UTC time must be text')
    v=datetime.fromisoformat(value.replace('Z','+00:00'))
    require(v.utcoffset()==timezone.utc.utcoffset(None),'non-UTC time')
    return v.timestamp()
def slot_of(t): return int(t)//SLOT*SLOT
def slot_text(t): return datetime.fromtimestamp(t,timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
def expected_tick(slot,workflow): return 'weather-pipeline-v1/'+slot+'/'+workflow
def workflow_inputs(workflow,slot_utc,tick_id):
    """Legacy/manual/scheduled blank inputs remain legal; invalid claims fail."""
    require(workflow in WORKFLOWS.values(),'wrong workflow')
    if not slot_utc and not tick_id: return None
    require(bool(slot_utc) and bool(tick_id),'partial dispatch correlation')
    t=ts(slot_utc)
    require(t==int(t) and t%SLOT==0 and slot_utc==slot_text(t),'misaligned UTC slot')
    require(tick_id==expected_tick(slot_utc,workflow),'wrong tick or workflow')
    return int(t)

def correlate(run,context=None,worker=None):
    """No slot from creation time alone. Worker POST204 isn't a run ID."""
    cslot=slot_of(ts(run['created']))
    raw={'candidate_slot':slot_text(cslot),'verified_slot':None,'status':'unassigned-legacy'}
    if context is None: return raw
    require(context.get('event')=='qa_dispatch_context' and context.get('schema')==1,'unsupported context')
    require(context.get('run_id')==run['run'] and context.get('run_attempt')==run.get('attempt',1) and
            context.get('workflow')==run['workflow'] and context.get('head_sha')==run.get('head_sha'),
            'context mismatch')
    slot=workflow_inputs(run['workflow'],context.get('slot_utc'),context.get('tick_id'))
    if slot is None: return raw
    require(run['event']=='workflow_dispatch','only explicit dispatch inputs can correlate an accepted tick')
    raw.update(status='slot-claimed-worker-proof-missing',claimed_slot=slot_text(slot))
    if worker is None: return raw
    require(worker.get('event')=='weather-pipeline-dispatch' and worker.get('schema')==1 and
            worker.get('workflow')==run['workflow'] and worker.get('slot_utc')==context['slot_utc'] and
            worker.get('tick_id')==context['tick_id'],'worker/context mismatch')
    require(worker.get('result') in ('dispatched','dispatched_past_stale_queue'),'dispatch not accepted')
    accepted=ts(worker['accepted_at']);created=ts(run['created'])
    # GitHub run creation can precede the POST response (accepted_at). Both
    # times must be at/after scheduled slot; >slot+300 remains a verified late
    # association, never assigned to the next tick.
    require(accepted>=slot and created>=slot,'dispatch before claimed slot')
    raw.update(verified_slot=slot_text(slot),status='late-dispatch' if max(accepted,created)>=slot+SLOT else 'verified',
               accepted_at=worker['accepted_at'])
    return raw

def duplicate_ticks(matches):
    seen={};out=[]
    for run,c in matches:
        slot=c.get('verified_slot')
        if slot is None:continue
        k=(run['workflow'],slot)
        prior=seen.setdefault(k,run['run'])
        if prior!=run['run']: out.append({'workflow':k[0],'slot':slot,'runs':sorted({prior,run['run']})})
    return out

def extract(run,artifacts):
    require(run['kind'] in WORKFLOWS and run['workflow']==WORKFLOWS[run['kind']],'kind mismatch')
    require(type(run['run']) is int and type(run['job']) is int,'missing exact run/job id')
    require(run['event'] in ('workflow_dispatch','schedule','push'),'unsupported event')
    require(run['conclusion'] in ('success','failure','cancelled'),'missing job result')
    f={'run':run['run'],'job':run['job'],'kind':run['kind'],'dispatch':correlate(run),
       'observed_source':None,'import_output':None,'pushes':[],'no_new_complete':None,
       'optional_missing':[],'raw_input_identity':None,'artifacts':[],
       'api_historical':None,'ui_historical':None}
    incomplete=[];retained=None; seen=set()
    for line in run['log_excerpt']:
        if '\x1b' in line or line in seen:continue # command echo isn't actual producer message
        seen.add(line);m=TS.fullmatch(line)
        if not m:continue
        at,msg=m.groups();require(ts(at)>=ts(run['created']),'producer event predates run')
        v=RY.fullmatch(msg)
        if v and run['kind']=='ry':
            fact={'valid_at':v[1],'provider':'DWD RADOLAN RY','nominal_identity_only':True,'observed_at':at}
            require(f['observed_source'] in (None,fact),'ambiguous RY scan')
            f['observed_source']=fact
            f['import_output']={'completed_at':at,'compressed_bytes':int(v[2])}
        v=HISTORY.fullmatch(msg)
        if v and run['kind']=='history':
            f['import_output']={'completed_at':at,'interval_count':int(v[1]),'compressed_bytes':int(v[2]),
                                'retained_reconciled_count':retained}
        if msg.startswith('Retained exact previously validated radar intervals '):
            retained=int(msg.rsplit(' ',1)[1])
        if msg.startswith('Incomplete run '): incomplete.append(msg)
        if msg=='No newer analysis' and run['kind']=='ruc':
            f['no_new_complete']={'observed_at':at,'newer_incomplete':list(incomplete),
                'meaning':'producer reported no newer complete analysis; exact previous/listed/source identity not printed'}
        v=RUC.fullmatch(msg)
        if v and run['kind']=='ruc':
            f['observed_source']={'valid_at':v[2],'run_at':v[2],'provider':'ICON-D2-RUC',
              'nominal_identity_only':True,'observed_at':at}
            f['import_output']={'completed_at':at,'tile_count':int(v[1])}
        if run['kind']=='ruc' and (msg.startswith('Unusable gust field:') or msg.startswith('RUC optional context unavailable:')):
            f['optional_missing'].append({'observed_at':at,'message':msg})
        v=PUSH.fullmatch(msg)
        if v:
            old,new,full,branch=v.groups()
            require(full=='HEAD' or (REF.fullmatch(full) and full.startswith(new)),'push ref mismatch')
            # Only exact branch-specific producer effects, not generic green job.
            allowed={'ry':{'mobile-radar-ry'},'history':{'mobile-radar-history'},
                     'ruc':{'mobile-live-data','mobile-live-history'}}
            require(branch in allowed[run['kind']],'unexpected publication branch')
            f['pushes'].append({'confirmed_at':at,'branch':branch,'previous_prefix':old,'new_prefix':new,
                                'logged_ref':None if full=='HEAD' else full})
    # Independent immutable retrieval at actual later time. An object proves
    # storage/access now, not a contemporaneous API response or UI consumption.
    for push in f['pushes']:
        candidates=[a for a in artifacts if a.get('branch')==push['branch'] and
                    a['ref'].startswith(push['new_prefix']) and
                    (push['logged_ref'] is None or a['ref']==push['logged_ref'])]
        if len(candidates)!=1:continue
        a=candidates[0];require(REF.fullmatch(a['ref']) and SHA.fullmatch(a['sha256']),'bad artifact evidence')
        require(ts(a['checked_at'])>=ts(push['confirmed_at']),'manifest observation before publication')
        if a.get('generated_at'):require(ts(a['generated_at'])<=ts(push['confirmed_at']),'metadata generation after push')
        if run['kind']=='ry' and f['observed_source'] is not None:
            require(ts(a['valid_at'])==ts(f['observed_source']['valid_at']) and
                    a['compressed_bytes']==f['import_output']['compressed_bytes'],'RY manifest mismatch')
        if run['kind']=='history':
            require(a.get('nonoverlap') is True and a['interval_count']==f['import_output']['interval_count'] and
                    a['compressed_bytes']==f['import_output']['compressed_bytes'],'history manifest mismatch')
        if run['kind']=='ruc' and f['observed_source'] is not None:
            require(ts(a['valid_at'])==ts(f['observed_source']['valid_at']),'RUC valid time mismatch')
        f['artifacts'].append({**a,'push_confirmed_at':push['confirmed_at'],
                              'history_api_proof':False,'ui_proof':False})
    return f

def retrospective_summary(facts):
    """Observed producer facts; never a denominator derived from run successes."""
    return {'producer_runs':len(facts),
      'ry_validated_nominal':sum(x['kind']=='ry' and x['observed_source'] is not None for x in facts),
      'history_output':sum(x['kind']=='history' and x['import_output'] is not None for x in facts),
      'ruc_no_new_complete':sum(x['kind']=='ruc' and x['no_new_complete'] is not None for x in facts),
      'ruc_new_output':sum(x['kind']=='ruc' and x['observed_source'] is not None for x in facts),
      'actual_push_events':sum(len(x['pushes']) for x in facts),
      'independent_later_artifact_observations':sum(len(x['artifacts']) for x in facts),
      'exact_dispatch_associations':sum(x['dispatch']['verified_slot'] is not None for x in facts),
      'exact_input_lineage':sum(x['raw_input_identity'] is not None for x in facts),
      'contemporaneous_api_proofs':sum(x['api_historical'] is not None for x in facts),
      'contemporaneous_ui_proofs':sum(x['ui_historical'] is not None for x in facts)}

def ledger_record(run,correlation,event,recorded_at,proof):
    """Adapter for future explicit structured events and exact slot correlation.

    Source/import events with only nominal identities become unknown; an
    immutable publication retrieval after the event must be passed separately.
    No unassigned historical fact is promoted to a timely ledger record.
    """
    s=correlation.get('verified_slot')
    if s is None:return None
    at=int(ts(event['observed_at'])); rec=int(ts(recorded_at))
    require(rec>=at,'collector timestamp before event')
    stage=event['stage']
    require(stage in ('source','import','publication'),'independent API/UI adapter required')
    kind=run['kind'];product={'ry':'mobile-radar-ry','history':'mobile-radar-history','ruc':'mobile-live-data'}[kind]
    require(event.get('product')==product and event.get('run_id')==run['run'] and
            event.get('run_attempt')==run.get('attempt',1),'event job mismatch')
    require(event.get('slot_utc')==s and event.get('tick_id')==expected_tick(s,run['workflow']),'event slot mismatch')
    status=event['status']; ev={'proof':proof}
    origin={'source':'producer','import':'producer','publication':'independent_manifest'}[stage]
    source=event.get('source')
    if status in ('new','unchanged','success','validated'):
        if (not isinstance(source,dict) or not source.get('source_id') or event.get('identity_strength')!='exact-input'):
            status='unknown';ev['reason']='exact input lineage missing; nominal valid time not source identity'
        else:
            ev['source']=source
            if stage=='import':ev['completed_at']=event['completed_at']
            if stage=='publication':
                require(event.get('independent_manifest_verified') is True,
                        'producer push alone is not independent manifest evidence')
                ev.update(artifact=event['artifact'],generated_at=event['generated_at'],published_at=event.get('published_at'))
    elif status in ('unknown','failed','external_unavailable'):ev['reason']=event['reason']
    else:raise ValueError('unsupported event status')
    return {'schema':1,'product':product,'slot':int(ts(s)),'stage':stage,
            'attempt':run.get('attempt',1),'observed_at':at,'recorded_at':rec,'origin':origin,'status':status,'evidence':ev}
