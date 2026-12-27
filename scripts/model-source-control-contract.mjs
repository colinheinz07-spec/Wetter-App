// Phase-1 source-control contracts only. Imported by tests, not by production.
// Actual inventory generation/verification, runner artifact adapters, and
// workflow dispatch authorization are deliberately not implemented here.
import {groups,nativeGroups,expected} from './model-hourly.mjs';
const TICK=300000,HOUR=3600000,MAX=16384,MAX_ATTEMPTS=64,MAX_DATE=8640000000000000;
export const CONTROL_ARTIFACT=Object.freeze({intent:'wetternah-model-control-intent-v1',result:'wetternah-model-control-result-v1',retentionDays:1,maxBytesPerArtifact:MAX,maxBytesPerRun:2*MAX});
const providers=['DWD','ECMWF','NOAA'],sha=/^[a-f0-9]{64}$/;
const modes=new Set(['native','compact','0.1','0.25']);
const stages=new Set(['reserved','post_accepted_unconfirmed','post_ambiguous','observed_running','confirmed_failed','published']);
const activeStages=new Set(['reserved','post_accepted_unconfirmed','post_ambiguous','observed_running']);
const intTime=t=>Number.isSafeInteger(t)&&t>=0&&t<=MAX_DATE;
const tick=t=>intTime(t)&&t%TICK===0;
const provider=id=>id.startsWith('icon-')?'DWD':id.startsWith('gfs')?'NOAA':'ECMWF';
const decision=(state,extra={})=>({state,...extra});
const addLane=(lanes,workflow,p,slot)=>{
 const key=workflow+'/'+p.id,run=expected({...p,lag:0},slot),kind=p.analysis?'analysis':workflow==='native-maps.yml'?'native':'existing_group';
 if(!lanes.has(key))lanes.set(key,{key,workflow,product:p.id,provider:provider(p.id),kind,candidateRun:run,minimumLead:p.analysis?0:p.lead,paths:[]});
 const lane=lanes.get(key);
 if(lane.candidateRun!==run||lane.minimumLead!==(p.analysis?0:p.lead))throw Error('conflicting product definition');
 lane.paths.push(p.path);
 // The publication manifest minimum and exact producer source coverage are
 // not always the same: hail is analysis-like in the coordinator but its
 // source product requires all 0..27 leads; ICON hourly/point can extend
 // the same-cycle 28-step prefix through +48.
 lane.sourceMinLead=workflow==='ruc-hail.yml'?27:((workflow==='icon-hourly.yml'||workflow==='native-points.yml')&&p.id==='icon-eu'&&run%(6*HOUR)!==0?48:lane.minimumLead);
 lane.sourceMaxLead=workflow==='icon-hourly.yml'||workflow==='native-points.yml'?48:workflow==='native-maps.yml'&&p.id==='ifs-short-de'?144:lane.sourceMinLead;
};
export function sourceControlPlan(slot){
 if(!tick(slot))throw Error('invalid source slot');
 const lanes=new Map();
 for(const group of groups)for(const p of group.products)addLane(lanes,group.workflow,p,slot);
 for(const p of nativeGroups)addLane(lanes,'native-maps.yml',p,slot);
 return {slot,lanes:[...lanes.values()],eps:{repo:'colinheinz07-spec/Wetter-App-Mobile',workflow:'mobile-eps.yml',provider:'DWD',candidateRun:Math.floor(slot/(3*HOUR))*3*HOUR,state:'separate_existing_repo_manifest_and_full_preflight'}};
}
const keyOf=a=>[a.lane,a.run,a.resolution,a.lead].join('|');
function validAttempt(a,lanes,now){
 if(!a||!lanes.has(a.lane)||!intTime(a.run)||a.run>now||!modes.has(a.resolution)||!Number.isInteger(a.lead)||a.lead<0||a.lead>384||typeof a.inventoryDigest!=='string'||!sha.test(a.inventoryDigest)||!stages.has(a.stage)||!intTime(a.attemptedAt)||a.attemptedAt<a.run||a.attemptedAt>now)return false;
 const noRun=a.stage==='reserved'||a.stage==='post_accepted_unconfirmed'||a.stage==='post_ambiguous';
 if(noRun?a.runId!==null:(!Number.isSafeInteger(a.runId)||a.runId<=0))return false;
 if(a.stage==='confirmed_failed'?(!intTime(a.retryNotBefore)||a.retryNotBefore<a.attemptedAt):a.retryNotBefore!==null)return false;
 return true;
}
export function readControlArtifact({bytes,trustedRunId,now,slot}={}){
 // Only accept the exact artifact of a verified same-workflow/main run.
 // No previous artifact (including expiration/outage) is NOT a clean slate.
 // Before one or more POSTs, a bounded intent artifact must be uploaded
 // durably. A second result artifact records outcome; on missing result,
 // the intent remains authoritative and reservations cannot be retried.
 if(typeof bytes!=='string'||Buffer.byteLength(bytes)>MAX||Buffer.byteLength(bytes)<1||!Number.isSafeInteger(trustedRunId)||trustedRunId<=0||!intTime(now)||!tick(slot)||slot>now)return decision('state_unavailable');
 let v;try{v=JSON.parse(bytes)}catch{return decision('state_invalid')}
 if(v?.schema!==1||v.owner!== 'colinheinz07-spec/Wetter-App'||v.workflow!=='model-hourly.yml'||v.runId!==trustedRunId||!tick(v.slot)||v.slot>=slot||!intTime(v.createdAt)||v.createdAt<v.slot||v.createdAt>now||now-v.createdAt>24*HOUR||!v.cooldown||typeof v.cooldown!=='object'||Array.isArray(v.cooldown)||Object.keys(v.cooldown).sort().join(',')!==[...providers].sort().join(',')||providers.some(p=>v.cooldown[p]!==null&&!intTime(v.cooldown[p]))||!Array.isArray(v.attempts)||v.attempts.length>MAX_ATTEMPTS)return decision('state_invalid');
 const lanes=new Set(sourceControlPlan(slot).lanes.map(l=>l.key));
 if(v.attempts.some(a=>!validAttempt(a,lanes,now))||new Set(v.attempts.map(keyOf)).size!==v.attempts.length)return decision('state_invalid');
 // Discard extra metadata rather than propagate unbounded arbitrary fields.
 const state={schema:1,owner:v.owner,workflow:v.workflow,runId:v.runId,slot:v.slot,createdAt:v.createdAt,cooldown:Object.fromEntries(providers.map(p=>[p,v.cooldown[p]])),attempts:v.attempts.map(a=>Object.fromEntries(['lane','run','resolution','lead','inventoryDigest','stage','attemptedAt','runId','retryNotBefore'].map(k=>[k,a[k]])))};
 return decision('state_verified',{stateData:state});
}
export function sourceImportPreflight({priorArtifact,slot,now,laneKey,resolution,lead,manifestState,activeLanes,expectedInventory,observedInventory}){
 if(!tick(slot)||!intTime(now)||now<slot||now-slot>=TICK)return decision('slot_expired');
 const lane=sourceControlPlan(slot).lanes.find(l=>l.key===laneKey);
 if(!lane||!modes.has(resolution)||!Number.isInteger(lead)||lead<lane.sourceMinLead||lead>lane.sourceMaxLead)return decision('invalid_lane');
 const nativeIFS=lane.workflow==='native-maps.yml'&&lane.product.startsWith('ifs');
 if(nativeIFS?!['0.1','0.25'].includes(resolution):(lane.kind==='native'||lane.kind==='analysis'?resolution!=='native':resolution!=='compact'))return decision('invalid_resolution');
 if(lane.product.startsWith('ifs-short')&&lane.workflow==='native-maps.yml'){
  const terminal=lane.product.endsWith('-de')?144:90;
  if(lead>terminal||lead%3)return decision('invalid_short_coverage');
 }else if(lead<lane.sourceMinLead||lead>lane.sourceMaxLead)return decision('invalid_coverage');
 if(manifestState==='preferred_upgrade'&&(!nativeIFS||resolution!=='0.1')||manifestState==='short_prefix_upgrade'&&(!nativeIFS||!lane.product.startsWith('ifs-short'))||manifestState==='hourly_prefix_upgrade'&&!['icon-hourly.yml','native-points.yml'].includes(lane.workflow))return decision('invalid_upgrade');
 const read=readControlArtifact({...priorArtifact,now,slot});if(read.state!=='state_verified')return decision(read.state);
 const stateData=read.stateData;
 const backoff=stateData.cooldown[lane.provider];
 if(backoff!==null&&(!intTime(backoff)||backoff>now))return decision('provider_backoff');
 if(!['missing','behind','preferred_upgrade','short_prefix_upgrade','hourly_prefix_upgrade'].includes(manifestState))return decision(manifestState==='current'?'publication_current':'publication_unknown');
 if(!(activeLanes instanceof Set))return decision('unknown_active_lanes');
 if(activeLanes.has(lane.key))return decision('lane_already_active');
 // expectedInventory must be derived from the exact importer's field/lead
 // contract, not a HEAD sentinel. observedInventory must enumerate the
 // same complete expected object set, not just 2 endpoints. Both will be
 // created by a reviewed provider adapter in a later phase.
 const e=expectedInventory,o=observedInventory;
 if(!e||!o||e.lane!==lane.key||o.lane!==lane.key||e.run!==lane.candidateRun||o.run!==lane.candidateRun||e.resolution!==resolution||o.resolution!==resolution||e.lead!==lead||o.lead!==lead||!Number.isSafeInteger(e.objects)||e.objects<1||o.objects!==e.objects||typeof e.digest!=='string'||!sha.test(e.digest)||o.digest!==e.digest||o.state!=='complete_inventory'||!intTime(o.checkedAt)||o.checkedAt<slot||o.checkedAt>now)return decision('complete_source_inventory_not_proven');
 const fingerprint={lane:lane.key,run:lane.candidateRun,resolution,lead,inventoryDigest:e.digest};
 const prev=stateData.attempts.find(a=>keyOf(a)===keyOf(fingerprint));
 // A changed source digest does not bypass an unresolved attempt of the
 // same generation; any new attempt must be verified via real run status.
 if(prev){
  if(activeStages.has(prev.stage))return decision('same_generation_unresolved');
  if(prev.stage==='published')return decision('same_generation_published');
  if(prev.stage!=='confirmed_failed'||!Number.isSafeInteger(prev.runId)||prev.runId<=0||!intTime(prev.retryNotBefore)||prev.retryNotBefore>now)return decision('retry_not_authorized');
 }
 return decision('candidate_requires_serial_reservation',{fingerprint,provider:lane.provider,workflow:lane.workflow,product:lane.product,existingImporterMustValidateAndPublish:true});
}
