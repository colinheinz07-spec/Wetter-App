// Pure/injected dry-run design. Not imported by model-hourly or Worker.
// Each transport method is ONE bounded metadata request; no POST,
// no live URLs fetched here, no decoder/publication change.
import {sourceControlPlan} from './model-source-control-contract.mjs';
import {dwdExpectedMetadata,dwdDirectory,parseDwdDirectory,dwdMetadataCoverage} from './dwd-source-metadata.mjs';
import {ecmwfExpected,gfsExpected,indexAndObject,ecmwfIndex,gfsIndex} from './paired-source-metadata.mjs';
import {readProgressArtifact,makeProgressArtifact,openSharedProgress,addCheckedMetadata,finishSharedProgress,progressHas,expectedIdentity} from './source-progress-ledger.mjs';
import {makeAuditCheckpoint} from './source-audit-checkpoint.mjs';
const TICK=300000,HOUR=3600000,MAX_CALLS=60,MAX_WALL=90000;
const range=(min,max,step=1)=>Array.from({length:Math.floor((max-min)/step)+1},(_,i)=>min+i*step);
const groupOf=e=>e.provider==='NOAA'?'NOAA/'+e.path.slice(0,e.path.lastIndexOf('/')):'ECMWF/'+e.path.slice(0,e.path.lastIndexOf('/'));
const isIFS=l=>l.product.startsWith('ifs')&&l.workflow==='native-maps.yml';
export function epsAuditExpected(run){
 // Exact URL convention from Mobile scripts/select-mobile-eps-cycle.py:
 // 20 member directories, two leads (6,12), plus shared D2 coords at +0.
 const cycle=encodeURIComponent(new Date(run).toISOString().slice(0,16)),base='https://opendata.dwd.de/weather/nwp/v1/m/icon-d2-eps/p/T_2M/r/'+cycle+'/e/';
 const coords=['CLON','CLAT'].map(field=>({url:dwdDirectory('icon-d2',field,run),leads:[0]}));
 const members=Array.from({length:20},(_,i)=>({url:base+String(i+1).padStart(2,'0')+'/s/',leads:[6,12]}));
 return [...coords,...members];
}
export function dryRunPlan(slot,{includeEPS=false}={}){
 const source=sourceControlPlan(slot),dirs=new Map(),groups=new Map(),lanes=[];
 for(const lane of source.lanes){
  const variants=[];
  for(const lead of range(lane.sourceMinLead,lane.sourceMaxLead,lane.product==='ifs-short-de'?3:1)){
   if(lane.provider==='DWD'){
    const e=dwdExpectedMetadata(lane,lead);variants.push({lead,resolution:lane.kind==='native'||lane.kind==='analysis'?'native':'compact',dwd:e});
    for(const d of e.dirs)dirs.set(d.url,{url:d.url,provider:'DWD'});
    for(const o of e.optional){const url=o.url.slice(0,o.url.lastIndexOf('/')+1);if(!dirs.has(url))dirs.set(url,{url,provider:'DWD',optional:true});}
   }else{
    const resolutions=isIFS(lane)?['0.1','0.25']:['0.25'];
    for(const resolution of resolutions){
     const x=lane.provider==='NOAA'?gfsExpected(lane,lead):ecmwfExpected(lane,resolution,lead),key=groupOf(x.entries[0]);
     if(!groups.has(key))groups.set(key,{group:key,provider:lane.provider,run:lane.candidateRun,entries:new Map()});
     for(const e of x.entries)groups.get(key).entries.set(e.path,e);
     variants.push({lead,resolution,group:key,entries:x.entries});
    }
   }
  }
  lanes.push({...lane,variants});
 }
 const epsDirs=includeEPS?epsAuditExpected(source.eps.candidateRun):[];
 for(const d of epsDirs)if(!dirs.has(d.url))dirs.set(d.url,{url:d.url,provider:'DWD',eps:true});
 return {slot,lanes,dirs:[...dirs.values()],groups:[...groups.values()].map(g=>({...g,entries:[...g.entries.values()].sort((a,b)=>a.lead-b.lead||(a.path<b.path?-1:a.path>b.path?1:0))})),eps:{...source.eps,providerCheck:includeEPS?'audit_separate_42_expected_metadata_objects':'not_checked_separate_existing_EPS_selector',cadenceManifestCheck:'not_performed_by_this_adapter',expectedDirs:epsDirs}};
}
const result=(state,extra={})=>({state,...extra});
export async function dryRunMetadata({slot,runId,priorArtifact,clock=()=>Date.now(),transport,maxCalls=MAX_CALLS,maxWall=MAX_WALL,readOnlyBootstrap=false,audit=null}={}){
 const started=clock();
 if(!Number.isSafeInteger(slot)||started<slot||started-slot>=TICK||!Number.isInteger(maxCalls)||maxCalls<1||maxCalls>MAX_CALLS||!Number.isInteger(maxWall)||maxWall<1||maxWall>MAX_WALL||!transport||typeof transport.directory!=='function'||typeof transport.catalog!=='function'||typeof transport.index!=='function')return result('invalid_dry_run');
 if(readOnlyBootstrap!==false&&readOnlyBootstrap!==true||readOnlyBootstrap&&priorArtifact!=null||audit!=null&&(readOnlyBootstrap||priorArtifact!=null||!['audit_bootstrap','audit_prior_verified_read_only'].includes(audit.state)||audit.slot!==slot||audit.runId!==runId||audit.reservationAuthority!==false))return result('invalid_dry_run',{requests:0});
 const auditOnly=audit!==null;
 // An explicit one-shot read-only bootstrap is NOT a trusted state and
 // must never invoke serialization/reservation/dispatch. It only measures
 // metadata from scratch; production callers still fail closed.
 const prior=auditOnly?{state:'audit_read_only',stateData:{progress:audit.progress,cooldown:audit.cooldown}}:readOnlyBootstrap?{state:'ephemeral_read_only',stateData:{progress:[],cooldown:{DWD:null,ECMWF:null,NOAA:null}}}:readProgressArtifact({...priorArtifact,slot,now:started});
 if(!readOnlyBootstrap&&!auditOnly){
  if(prior.state!=='state_verified')return result(prior.state,{requests:0});
  const pre=makeProgressArtifact({prior,runId,slot,now:started,progress:[]});
  if(pre.state!=='state_serialized')return result(pre.state,{requests:0});
 }
 const plan=dryRunPlan(slot,{includeEPS:auditOnly}),deadline=Math.min(started+maxWall,slot+TICK-1),blocked=new Set(),cooldown={},logs=[],directories=new Map(),opened=new Map();
 let calls=0,stopped=null;
 const stoppedProvider=provider=>blocked.has(provider)||(prior.stateData.cooldown[provider]??0)>clock();
 async function call(provider,kind,key,fn){
  const now=clock();
  if(stopped)return {skipped:stopped};
  if(stoppedProvider(provider))return {skipped:'provider_backoff'};
  if(calls>=maxCalls||now>=deadline||now<started){stopped=calls>=maxCalls?'request_cap':'deadline';return {skipped:stopped};}
  calls++;
  const controller=new AbortController();let timer;
  let response;
  try{
   response=await Promise.race([Promise.resolve().then(()=>fn({signal:controller.signal,deadline})),new Promise(resolve=>{timer=setTimeout(()=>{controller.abort();resolve({status:0,error:'deadline'});},Math.max(1,deadline-now))})]);
  }catch{response={status:0,error:'transport_failure'}}
  finally{clearTimeout(timer)}
  const finish=clock(),status=Number.isInteger(response?.status)?response.status:0;
  logs.push({provider,kind,key,startedAt:now,finishedAt:finish,status,error:response?.error??response?.catalogError??null});
  if(response?.globalStop){stopped=response.error||'transport_global_stop';return {skipped:stopped,status};}
  if(response?.stopProvider||[401,403,429].includes(status)||status>=500||status===0){
   blocked.add(provider);
   const defaultMs=status===401||status===403?15*60000:5*60000;
   const retry=Number.isSafeInteger(response?.retryAfterUntil)&&response.retryAfterUntil>=finish&&response.retryAfterUntil<=8640000000000000?response.retryAfterUntil:finish+defaultMs;
   cooldown[provider]=Math.max(cooldown[provider]||0,retry);
  }
  if(finish>=deadline||finish<now){stopped='deadline';return {skipped:'deadline',status};}
  return response||{status:0};
 }
 // All metadata discovery precedes deep index checks. At most one request
 // in flight total; explicit block halts that provider immediately.
 for(const d of plan.dirs){
  const r=await call('DWD','directory',d.url,o=>transport.directory(d,o));
  const log=!r.skipped&&logs.at(-1)?.key===d.url?logs.at(-1):null;
  if(r.status===200&&!r.error){
   const parsed=parseDwdDirectory({requestedUrl:d.url,finalUrl:r.finalUrl,body:r.body});
   if(log){log.parseState=parsed.state;log.parsedRows=parsed.rows?.length??null;log.minLead=parsed.rows?.length?Math.min(...parsed.rows.map(x=>x.lead)):null;log.maxLead=parsed.rows?.length?Math.max(...parsed.rows.map(x=>x.lead)):null;}
   if(parsed.state==='parsed_directory')directories.set(d.url,parsed);
  }else if(log){log.parseState='not_parsed_http_or_transport';log.parsedRows=null;}

 }
 for(const g of plan.groups){
  const r=await call(g.provider,'catalog',g.group,o=>transport.catalog(g,o));
  // Complete means provider response wasn't truncated/partial; names-only
  // entries remain useful in this slot but never resume cached index proof.
  const log=!r.skipped&&logs.at(-1)?.key===g.group?logs.at(-1):null;
  if(log){log.catalogParseState=r.status===200&&!r.error&&r.complete===true?'parsed_complete_listing':r.status===200&&!r.error?'catalog_unproven':'not_parsed_http_or_transport';log.namedCounts=r.catalogCounts??null;}
  if(r.status!==200||r.error||r.complete!==true||!Array.isArray(r.items))continue;
  const items=[];
  for(const x of r.items){
   const e=g.entries.find(e=>e.path===x?.path);if(!e)continue;
   try{const pair=indexAndObject(e,x.origin);if(x.indexUrl!==pair.index||x.dataUrl!==pair.data)continue;}catch{continue}
   if(x.indexPresent===true&&x.dataPresent===true)items.push({...x,provider:g.provider});
  }
  const p=openSharedProgress({...g,listing:{state:'complete_catalog',items},prior:prior.stateData.progress.find(x=>x.group===g.group),now:clock()});
  if(log){log.catalogAcceptedPairs=items.length;log.progressOpenState=p.state;}
  if(p.state==='progress_open')opened.set(g.group,p);
 }
 // Complete all discovery first, then fair round-robin one index at a time
 // across providers/groups. Missing catalog objects are not downloaded.
 const cursors=new Map(plan.groups.map(g=>[g.group,0])),readyPaths=new Map();
 for(const g of plan.groups){
  const p=opened.get(g.group),ready=new Set();
  if(p)for(const l of plan.lanes)for(const v of l.variants)if(v.group===g.group&&v.entries.every(e=>p.byPath.has(e.path)))for(const e of v.entries)ready.add(e.path);
  readyPaths.set(g.group,ready);
 }
 function gatherProgress(at){
  const progress=[];
  for(const g of plan.groups){
   const p=opened.get(g.group);
   if(p){const f=finishSharedProgress(p,at);if(f.state==='progress_serializable')progress.push(f.record);}
   else {const x=prior.stateData.progress.find(p=>p.group===g.group&&p.expected===expectedIdentity(g.entries)&&at-p.checkedAt<=HOUR);if(x)progress.push(x);}
  }
  return progress;
 }
 let advance=true;
 while(advance&&!stopped){
  advance=false;
  for(const g of plan.groups){
   if(stopped)break;
   const p=opened.get(g.group);if(!p||stoppedProvider(g.provider))continue;
   let i=cursors.get(g.group);
   while(i<g.entries.length&&(progressHas(p,g.entries[i])||!readyPaths.get(g.group).has(g.entries[i].path)))i++;
   cursors.set(g.group,i+1);if(i>=g.entries.length)continue;
   advance=true;const e=g.entries[i],x=p.byPath.get(e.path);
   // No index request until at least one full candidate variant's paired
   // object names are visible, and the catalog supplies actual sizes.
   if((!Number.isSafeInteger(x.indexSize)||x.indexSize<=0||!Number.isSafeInteger(x.dataSize)||x.dataSize<=0)&&!(g.provider==='ECMWF'&&transport.canVerifyObjectMetadata===true))continue;
   const r=await call(g.provider,'index',e.path,o=>transport.index(e,x,o));if(r.status!==200||r.error)continue;
   let current=x;
   if(r.objectMetadata){
    const y=r.objectMetadata;
    if(y.path!==x.path||y.provider!==x.provider||y.origin!==x.origin||y.indexUrl!==x.indexUrl||y.dataUrl!==x.dataUrl||!Number.isSafeInteger(y.indexSize)||y.indexSize<=0||!Number.isSafeInteger(y.dataSize)||y.dataSize<=0)continue;
    if(x.indexSize!=null&&x.indexSize!==y.indexSize||x.dataSize!=null&&x.dataSize!==y.dataSize||x.indexIdentity!=null&&x.indexIdentity!==y.indexIdentity||x.dataIdentity!=null&&x.dataIdentity!==y.dataIdentity)continue;
    current=y;p.byPath.set(e.path,y);
   }
   const parse=g.provider==='NOAA'?gfsIndex:ecmwfIndex;
   const evidence=parse(e,x.origin,{requestedUrl:x.indexUrl,finalUrl:r.finalUrl,dataUrl:current.dataUrl,body:r.body,indexSize:current.indexSize,dataSize:current.dataSize});
   const accepted=addCheckedMetadata(p,e,{...evidence,indexSize:current.indexSize,dataSize:current.dataSize},clock());
   if(!readOnlyBootstrap&&accepted.state==='metadata_recorded'){
    const cap=auditOnly?makeAuditCheckpoint(audit,{now:clock(),cooldown,progress:gatherProgress(clock())}):makeProgressArtifact({prior,runId,slot,now:clock(),cooldown,progress:gatherProgress(clock())});
    if(!['state_serialized','audit_checkpoint_serialized'].includes(cap.state)){stopped=cap.state;break;}
   }
  }
 }
 const finished=clock(),progress=readOnlyBootstrap?[]:gatherProgress(finished);
 const artifact=auditOnly?makeAuditCheckpoint(audit,{now:finished,cooldown,progress}):readOnlyBootstrap?{state:'ephemeral_read_only'}:makeProgressArtifact({prior,runId,slot,now:finished,cooldown,progress});
 const lanes=plan.lanes.map(l=>{
  const variants=l.variants.map(v=>{
   if(v.dwd){
    const c=dwdMetadataCoverage(v.dwd,v.dwd.dirs.map(d=>directories.get(d.url)).filter(Boolean));
    const optional=v.dwd.optional.map(o=>({field:o.field,run:o.run,lead:o.lead,available:directories.get(o.url.slice(0,o.url.lastIndexOf('/')+1))?.rows?.some(r=>r.lead===o.lead)??null}));
    return {lead:v.lead,resolution:v.resolution,state:c.state,objects:c.objects,present:c.present,optional};
   }
   const p=opened.get(v.group),present=p?v.entries.filter(e=>progressHas(p,e)).length:0;
   return {lead:v.lead,resolution:v.resolution,state:!p?'catalog_unproven':present===v.entries.length?'complete_metadata_inventory':'pending_metadata_inventory',objects:v.entries.length*2,present:present*2};
  });
  const relevant=logs.filter(x=>x.provider===l.provider&&(l.provider==='DWD'?l.variants.some(v=>v.dwd?.dirs.some(d=>d.url===x.key)||v.dwd?.optional.some(o=>o.url.startsWith(x.key))):l.variants.some(v=>x.key===v.group||v.entries?.some(e=>e.path===x.key))));
  return {lane:l.key,provider:l.provider,candidateRun:l.candidateRun,firstCheckStartedAt:relevant.length?relevant[0].startedAt:null,lastCheckFinishedAt:relevant.length?relevant.at(-1).finishedAt:null,providerBlocked:stoppedProvider(l.provider),variants};
 });
 let eps={...plan.eps,expectedDirs:undefined};
 if(auditOnly){
  let present=0,pending=0,unknown=0;
  const observed=logs.filter(x=>plan.eps.expectedDirs.some(d=>d.url===x.key));
  for(const d of plan.eps.expectedDirs)for(const lead of d.leads){
   const parsed=directories.get(d.url),log=observed.find(x=>x.key===d.url);
   if(parsed){parsed.rows.some(r=>r.lead===lead)?present++:pending++;}
   else if(log?.status===404)pending++;
   else unknown++;
  }
  eps={...eps,providerCheck:present===42?'complete_metadata_inventory':unknown?'provider_metadata_unknown_or_partial':'pending_metadata_inventory',expectedObjects:42,namedObjectsPresent:present,pendingObjects:pending,unknownObjects:unknown,firstCheckStartedAt:observed[0]?.startedAt??null,lastCheckFinishedAt:observed.at(-1)?.finishedAt??null,existingEPSSelectorStillAuthoritative:true,metadataOnly:true};
 }
 return result(artifact.state==='state_serialized'||artifact.state==='audit_checkpoint_serialized'||readOnlyBootstrap?'dry_run_metadata_only':artifact.state,{stateMode:auditOnly?audit.state+'_no_reservation_authority':readOnlyBootstrap?'untrusted_ephemeral_no_reservation_authority':'verified_test_checkpoint',reservationAuthority:false,startedAt:started,finishedAt:finished,requests:calls,stopped,logs,lanes,eps,progressArtifact:artifact.state==='state_serialized'?artifact.bytes:null,auditCheckpoint:artifact.state==='audit_checkpoint_serialized'?artifact.bytes:null,dispatch:false});
}
