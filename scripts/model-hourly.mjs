import {publicationReader} from './model-publication-read.mjs';
import {recoverImagery} from './imagery-recovery.mjs';
import {pathToFileURL} from 'node:url';
const HOUR=3600000, active=new Set(['queued','in_progress','waiting','pending','requested']);
export const DATA_REPO='colinheinz07-spec/Wetter-App';
const compact=(id,cadence,lag,lead,offset=0)=>({id,path:'main/data/'+id+'.meta.json',cadence,lag,lead,offset,compact:true});
const native=(id,cadence,lag,lead,offset=0,files=['index.json'])=>files.map(file=>({id,path:'generated-native-'+id+'/'+file,cadence,lag,lead,offset}));
const point=(id,cadence,lag)=>({id,path:'generated-points-'+id+'/point-index.json',cadence,lag,lead:27,hourlyPoint:true});
const hourly=(id,cadence,lag)=>({...compact(id,cadence,lag,27),path:'main/data/'+id+'-hourly.meta.json',hourlySurface:true});
export const groups=[
 {workflow:'icon-data.yml',products:[compact('icon-d2',3,2,48),compact('icon-eu',6,3,120)]},
 // EU intermediate initializations every 3h have a validated 48h hourly prefix.
 // Keep 120h compact/native products on their full six-hour initialization cycle.
 {workflow:'icon-hourly.yml',products:[hourly('icon-d2',3,2),hourly('icon-eu',3,3)]},
 // Native point tiles read and validate original DWD data independently.
 // An hourly surface-job dispatch is not a dependency or publication proof.
 // Both workflows retain their own active-lane and previous-generation guard.
 {workflow:'native-points.yml',products:[point('icon-d2',3,2),point('icon-eu',3,3)]},
 {workflow:'ifs-data.yml',products:[compact('ifs',12,10,240),compact('ifs-short',12,8,90,6),compact('aifs',6,4,360),compact('aifs-ens-control',6,5,360)]},
 {workflow:'gfs-data.yml',products:[compact('gfs',6,5,240)]},
 {workflow:'ruc-live.yml',products:[{id:'icon-d2-ruc',path:'generated-live-ruc/index.json',cadence:1,lag:1,analysis:true}]},
 {workflow:'ruc-hail.yml',products:[{id:'icon-d2-ruc',path:'generated-native-icon-d2-ruc/index.json',cadence:1,lag:1,analysis:true}]}
];
export const nativeGroups=[
 ...native('icon-d2',3,2,48), ...native('icon-eu',6,3,120),
 ...native('ifs',12,10,240,0,['index.json','point-index.json']),
 ...native('ifs-short',12,8,90,6,['index.json','point-index.json']),
 ...native('gfs',6,5,240,0,['index.json','point-index.json']),
 ...native('aifs',6,4,360,0,['index.json','point-index.json']),
 ...native('aifs-ens-control',6,5,360,0,['index.json','point-index.json']),
 ...native('icon-d2-de',3,2,48), ...native('icon-eu-de',6,3,120),
 ...native('ifs-de',12,10,360), ...native('ifs-short-de',12,8,90,6),
 ...native('gfs-de',6,6,384)
];
const nativeIds=[...new Set(nativeGroups.map(x=>x.id))];
// Exact three scheduled matrices from native-maps.yml. A workflow run can
// remain pending after its plan completed and one matrix lane is queued
// behind a publishing lane. Only a complete, known scheduled matrix is
// sufficient to distinguish its occupied lanes from unrelated free ones.
const scheduledNativeMatrices=[
 nativeIds.filter(id=>!['ifs','ifs-de','gfs-de'].includes(id)),
 ['ifs','ifs-de'],['gfs-de']
];
const pendingScheduledMatrix=r=>r?.status==='pending'&&r?.event==='schedule';

export function expected(product,slot){
 const {cadence,lag,offset=0}=product;
 return (Math.floor((slot-(lag+offset)*HOUR)/(cadence*HOUR))*cadence+offset)*HOUR;
}
const names={'ifs-short':'IFS','aifs-ens-control':'AIFS-ENS Control'};
export function checkManifest(product,d,slot,now){
 const model=product.id.replace(/-de$/,'');
 const run=Date.parse(d?.run),built=Date.parse(d?.generated);
 if(d?.model!==(names[model]||model.toUpperCase())||!Number.isFinite(run)||!Number.isFinite(built)||run>now||built<run||built>now+5*60000)
  return {state:'invalid',expected:new Date(expected(product,slot)).toISOString()};
 const hours=d.hours,lead=product.compact?d.maxHour:Array.isArray(hours)&&hours.length&&hours[0]===0&&hours.every((h,i)=>Number.isInteger(h)&&(!i||h>hours[i-1]))?hours.at(-1):null;
 const target=expected(product,slot);
 // The compact and native IFS-main producers both refuse cycles older than 19h.
 // Do not wait for the nominal 10h publication lag when that ceiling is already crossed.
 const expiredMainIFS=model==='ifs'&&now-run>19*HOUR;
 const shortNative=model==='ifs-short'&&!product.compact;
 const expiredShortNative=shortNative&&now-run>16*HOUR;
 const stride=product.id.endsWith('-de')?3:6,terminal=product.id.endsWith('-de')?144:90;
 const shortLead=shortNative&&d.grid?.step===.1&&run%(12*HOUR)===6*HOUR&&Array.isArray(hours)&&hours.length&&hours.every((h,i)=>h===i*stride)&&lead>=90&&lead<=terminal?lead:null;
 return {state:(!product.analysis&&(!Number.isInteger(lead)||lead<product.lead))||run<target||expiredMainIFS||expiredShortNative||(shortNative&&shortLead===null)?'behind':'current',run:d.run,generated:d.generated,expected:new Date(target).toISOString(),...(shortNative?{lead:shortLead}:{}),...((product.hourlyPoint||product.hourlySurface)&&Number.isInteger(lead)&&lead>=27&&lead<=48&&(!product.hourlyPoint||hours.every((h,i)=>h===i))?{hourlyLead:lead}:{})};
}
function nativeLaneSnapshot(runs,jobLists){
 const blocked=new Set();
 for(const r of runs.filter(x=>active.has(x.status)&&x.event!=='pull_request')){
  const unknown=reason=>({blocked:null,reason,runId:Number.isSafeInteger(r.id)?r.id:null,event:r.event,runStatus:r.status});
  if(!Number.isSafeInteger(r.id))return unknown('invalid_run_id');
  if(r.status!=='in_progress'&&!pendingScheduledMatrix(r))return unknown('run_not_started');
  const list=jobLists.get(r.id);
  if(!list)return unknown('missing_job_list');
  if(!Array.isArray(list.jobs)||list.total_count!==list.jobs.length)return unknown('incomplete_job_list');
  const plans=list.jobs.filter(j=>j.name==='plan');
  if(plans.length!==1||plans[0].conclusion!=='success'||plans[0].status!=='completed')return unknown('plan_not_confirmed');
  const lanes=list.jobs.filter(j=>j.name!=='plan');
  if(!lanes.length)return unknown('matrix_not_visible');
  const ids=new Set(),busy=new Set();
  for(const j of lanes){
   const match=/^import \(([^,()]+)(?:,\s*(-de))?\)$/.exec(j.name);
   const id=match&&match[1]+(match[2]||'');
   if(!nativeIds.includes(id))return unknown('unexpected_matrix_job');
   if(ids.has(id))return unknown('duplicate_matrix_job');
   ids.add(id);
   if(!(active.has(j.status)||j.status==='completed'))return unknown('unexpected_job_status');
   if(active.has(j.status))busy.add(id);
  }
  if(pendingScheduledMatrix(r)&&(!busy.size||!scheduledNativeMatrices.some(expected=>expected.length===ids.size&&expected.every(id=>ids.has(id)))))return unknown('pending_matrix_not_confirmed');
  for(const id of busy)blocked.add(id);

 }
 return {blocked};
}
export function activeNativeProducts(runs,jobLists){return nativeLaneSnapshot(runs,jobLists).blocked;}
const runHistoryOK=runs=>Array.isArray(runs)&&runs.every(r=>active.has(r.status)||r.status==='completed');
// Early recovery must not assume the latest 30 runs include older queued jobs.
export async function activeWorkflowRuns(api,workflow){
 const runs=[];
 for(const status of active){
  const r=await api('workflows/'+workflow+'/runs?branch=main&status='+status+'&per_page=100');
  if(!Array.isArray(r?.workflow_runs)||!Number.isInteger(r.total_count)||r.total_count!==r.workflow_runs.length||r.total_count>=100||r.workflow_runs.some(x=>!Number.isSafeInteger(x.id)||!active.has(x.status)||!Number.isFinite(Date.parse(x.created_at))))throw Error('incomplete active workflow history');
  runs.push(...r.workflow_runs);
 }
 return [...new Map(runs.map(r=>[r.id,r])).values()];
}
// Source readiness is a hint, not a publication or change to the model clock.
export async function probeIFSMain(args){return probeIFSInventory({...args,short:false});}
export async function probeIFSShort(args){return probeIFSInventory({...args,short:true});}
async function probeIFSInventory({run,lead,resolution,read,short}){
 const validLead=short?Number.isInteger(lead)&&lead>=90&&lead<=144&&lead%3===0:[240,360].includes(lead);
 if(!validLead||![.1,.25].includes(resolution)||!Number.isInteger(run)||run%(12*HOUR)!==(short?6*HOUR:0))throw Error('invalid IFS probe');
 const stamp=new Date(run).toISOString().replace(/[-:T]/g,'').slice(0,10),day=stamp.slice(0,8),hh=stamp.slice(8,10);
 const base='https://data.ecmwf.int/forecasts/'+day+'/'+hh+'z/ifs/'+(resolution===.1?'0p1':'0p25')+'/oper/'+stamp+'0000-';
 const checks=[lead,0].flatMap(h=>(resolution===.1?['-sfc','-pl']:['']).map(s=>({h,s,url:base+h+'h-oper-fc'+s+'.index'})));
 for(const {h,s,url} of checks){
  // The exact same ECMWF product can arrive at official mirrors before the
  // primary. Never bypass explicit access/rate limits or Retry-After.
  const suffix=url.slice('https://data.ecmwf.int/forecasts/'.length);
  const origins=[url,'https://storage.googleapis.com/ecmwf-open-data/'+suffix,'https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com/'+suffix];
  let r,missing=0,transient=0;
  for(const origin of origins){
   try{r=await read(origin);}catch{transient++;continue;}
   if(r.ok)break;
   if(r.retryAfter||r.headers?.get?.('Retry-After')||[401,403,429].includes(r.status))return 'blocked';
   if(r.status===404){missing++;continue;}
   if([408,500,502,503,504].includes(r.status)){transient++;continue;}
   return 'unknown';
  }
  if(!r?.ok){if(missing===origins.length)return 'pending';if(missing>0&&missing+transient===origins.length)return 'unavailable';return 'unknown';}
  let rows;try{rows=(await r.text()).trim().split(/\r?\n/).map(x=>JSON.parse(x));}catch{return 'unknown'}
  if(!rows.length||rows.some(x=>!Number.isInteger(x._offset)||x._offset<0||!Number.isInteger(x._length)||x._length<=0))return 'unknown';
  if(s==='-pl'){if(!rows.some(x=>x.levtype==='pl'))return 'pending';}
  else{const surface=new Set(rows.filter(x=>x.levtype==='sfc').map(x=>x.param));const required=['2t','2d','msl','tcc','10u','10v',...(h===0?[]:['tp'])];if(!required.every(k=>surface.has(k))||(short&&resolution===.25&&!rows.some(x=>x.levtype==='pl')))return 'pending';}
 }
 return 'ready';
}
export async function planIFSNativeReadiness({id,rows,products,now,probe,read}){
 const required=products.filter(p=>p.id===id),due=required.some(p=>rows.get(p.path)?.state!=='current');
 const cycle=Math.floor(now/(12*HOUR))*12*HOUR;
 if(required.every(p=>Date.parse(rows.get(p.path)?.run)===cycle))return {due,reason:due?'manifest_due':'already_current'};
 const regional=id==='ifs-de',lead=regional?360:240;
 const check=async resolution=>{try{return await probe({run:cycle,lead,resolution})}catch{return 'unknown'}};
 const nativeResult=await check(.1);
 if(nativeResult==='ready')return {due:true,reason:'native_ready'};
 if(nativeResult==='blocked')return {due:false,reason:'source_blocked'};
 if(!['pending','unavailable'].includes(nativeResult))return {due,reason:'native_unknown'};
 const coarseResult=await check(.25);
 if(coarseResult==='blocked')return {due:false,reason:'source_blocked'};
 if(coarseResult==='pending')return {due:false,reason:'source_pending'};
 if(coarseResult!=='ready')return {due,reason:'fallback_unknown'};
 const branch='ifs-fallback'+(regional?'-de':''),paths=regional?['index.json']:['index.json','point-index.json'];
 const hours=regional?[...Array.from({length:49},(_,i)=>i*3),...Array.from({length:36},(_,i)=>150+i*6)]:Array.from({length:41},(_,i)=>i*6);
 let generated=null;
 for(const path of paths){
  let response,m;try{response=await read('generated-native-'+branch+'/'+path);if(response.status===404)return {due:true,reason:'fallback_ready'};if(!response.ok)return {due,reason:'fallback_manifest_unknown'};m=await response.json();}catch{return {due,reason:'fallback_manifest_unknown'}}
  const built=Date.parse(m?.generated),valid=m?.schema===(path==='index.json'?2:3)&&m.model==='IFS'&&m.sourceProduct===branch&&m.sourceResolutionDegrees===.25&&Math.abs(m.grid?.step-.25)<1e-8&&Date.parse(m.run)===cycle&&Number.isFinite(built)&&built>=cycle&&built<=now+300000&&Array.isArray(m.hours)&&m.hours.length===hours.length&&m.hours.every((h,i)=>h===hours[i])&&(generated===null||generated===m.generated);
  if(!valid)return {due:true,reason:'fallback_ready'};generated=m.generated;
 }
 return {due:false,reason:'fallback_already_published'};
}
// Check the latest short cycle even before its nominal publication lag. A
// healthy native prefix is authoritative per lead; independently probe only
// the next missing lead, and never vote a second IFS family.
export async function planIFSShortReadiness({id,rows,products,now,probe,read,nativeOnly=false}){
 const required=products.filter(p=>p.id===id),due=required.some(p=>rows.get(p.path)?.state!=='current');
 const cycle=Math.floor((now-6*HOUR)/(12*HOUR))*12*HOUR+6*HOUR;
 const regional=id==='ifs-short-de',stride=regional?3:6,terminal=regional?144:90;
 const current=required.map(p=>rows.get(p.path));const nativeLead=current.every(r=>Date.parse(r?.run)===cycle&&Number.isInteger(r?.lead)&&r.lead>=90&&r.lead<=terminal)?Math.min(...current.map(r=>r.lead)):0;
 if(nativeLead===terminal)return {due:false,reason:'already_current'};
 const check=async(resolution,lead)=>{try{return await probe({run:cycle,lead,resolution})}catch{return 'unknown'}};
 const nativeResult=await check(.1,nativeLead?nativeLead+stride:90);
 if(nativeResult==='ready')return {due:true,reason:'native_ready'};
 if(nativeResult==='blocked')return {due:false,reason:'source_blocked'};
 if(nativeOnly)return {due:false,reason:nativeResult==='pending'?'source_pending':'native_unknown'};
 if(!['pending','unavailable'].includes(nativeResult))return {due,reason:'native_unknown'};
 const branch='ifs-short-fallback'+(regional?'-de':''),paths=regional?['index.json']:['index.json','point-index.json'];
 let coarseLead=0,generated=null;
 for(const path of paths){
  let r,m;try{r=await read('generated-native-'+branch+'/'+path);if(r.status===404){coarseLead=0;break;}if(!r.ok)return {due,reason:'fallback_manifest_unknown'};m=await r.json();}catch{return {due,reason:'fallback_manifest_unknown'}}
  const h=m?.hours,built=Date.parse(m?.generated),valid=m?.schema===(path==='index.json'?2:3)&&m.model==='IFS'&&m.sourceProduct===branch&&m.sourceResolutionDegrees===.25&&Math.abs(m.grid?.step-.25)<1e-8&&Date.parse(m.run)===cycle&&Number.isFinite(built)&&built>=cycle&&built<=now+300000&&Array.isArray(h)&&h.length&&h.every((v,i)=>v===i*stride)&&h.at(-1)>=90&&h.at(-1)<=terminal&&(generated===null||generated===m.generated&&coarseLead===h.at(-1));
  if(!valid){coarseLead=0;break;}coarseLead=h.at(-1);generated=m.generated;
 }
 const best=Math.max(nativeLead,coarseLead);
 if(best===terminal)return {due:false,reason:'fallback_already_published'};
 const coarseResult=await check(.25,best?best+stride:90);
 if(coarseResult==='ready')return {due:true,reason:'fallback_ready'};
 if(coarseResult==='blocked')return {due:false,reason:'source_blocked'};
 if(coarseResult==='pending')return {due:false,reason:'source_pending'};
 return {due,reason:'fallback_unknown'};
}
export async function missingWarningBundles({rows,read,slot,now,log=()=>{}}) {
 const repairs=new Set();
 for(const id of ['icon-d2-de','icon-eu-de','ifs-de','ifs-short-de','gfs-de']){
  for(const product of [id,...(id.startsWith('ifs')?[id.replace(/-de$/,'-fallback-de')]:[])]){
   const root='generated-native-'+product+'/';
   try {
    let m=rows.get(root+'index.json');
    if(product!==id){const r=await read(root+'index.json',slot);if(!r.ok)continue;m=await r.json();if(m.schema!==2||m.model!=='IFS'||m.sourceProduct!==product||m.grid?.step!==.25||m.sourceResolutionDegrees!==.25)continue;}
    const run=Date.parse(m?.run),built=Date.parse(m?.generated);
    if(!Number.isFinite(run)||!Number.isFinite(built)||run>now||built<run||built>now+5*60000||now-run>(id==='icon-d2-de'?18:24)*HOUR)continue;
    const r=await read(root+'warning-bundle/index.json',slot);if(r.status!==404)continue;
    const marker=await read(root+'warning-bundle/unavailable.json',slot);
    if(marker.ok){const v=await marker.json();if(v.schema===1&&v.reason==='size_budget'&&v.run===m.run&&v.generated===m.generated)continue;continue;}
    if(marker.status!==404)continue;
    repairs.add(id);log({kind:'warning-bundle-repair',product,run:m.run,state:'missing_confirmed'});
   }catch{log({kind:'warning-bundle-repair',product,state:'unknown'});}
  }
 }
 return repairs;
}
// The source-mode terminal/start checks are bounded availability hints. Actual
// completeness, meteorology and no-regression publication are still verified by
// the existing native importer. No extra model families or duplicate votes.
export async function probeNativeSentinels({id,run,head}){
 const p=nativeGroups.find(p=>p.id===id);
 if(!p||id.startsWith('ifs')||!Number.isSafeInteger(run)||run%(p.cadence*HOUR)!==0||typeof head!=='function')return 'unknown';
 const family=id.replace(/-de$/,''),stamp=new Date(run).toISOString().replace(/[-:T]/g,'').slice(0,10),day=stamp.slice(0,8),hh=stamp.slice(8,10);
 const pad=(n,w)=>String(n).padStart(w,'0'),urls=[];
 if(family.startsWith('icon-')){
  const base='https://opendata.dwd.de/weather/nwp/v1/m/'+family+'/p/',cycle=encodeURIComponent(new Date(run).toISOString().slice(0,16));
  urls.push(base+'T_2M/r/'+cycle+'/s/PT000H00M.grib2',base+'TOT_PREC/r/'+cycle+'/s/PT'+pad(p.lead,3)+'H00M.grib2');
 }else if(family==='gfs'){
  const base='https://noaa-gfs-bdp-pds.s3.amazonaws.com/gfs.'+day+'/'+hh+'/atmos/gfs.t'+hh+'z.pgrb2.0p25.f';
  urls.push(base+'000.idx',base+pad(p.lead,3)+'.idx');
 }else if(family==='aifs'||family==='aifs-ens-control'){
  const ensemble=family.endsWith('control'),stream=ensemble?'enfo':'oper',kind=ensemble?'cf':'fc',model=ensemble?'aifs-ens':'aifs-single';
  const base='https://data.ecmwf.int/forecasts/'+day+'/'+hh+'z/'+model+'/0p25/'+stream+'/'+stamp+'0000-';
  urls.push(base+'0h-'+stream+'-'+kind+'.index',base+p.lead+'h-'+stream+'-'+kind+'.index');
 }else return 'unknown';
 const rs=await Promise.all(urls.map(async u=>{try{return (await head(u)).status}catch{return null}}));
 return rs.every(s=>s===200)?'ready':rs.some(s=>s!==200&&s!==404)?'unknown':'pending';
}
export async function coordinate({slot,now,read,history,jobs,dispatch,log=()=>{},pause=async()=>{},probe=null,probeShort=null,probeNative=null,repairBundles=false,sourceProbe=null}){
 const early=sourceProbe!==null;
 if(early&&(!Array.isArray(sourceProbe)||sourceProbe.length<1||sourceProbe.length>nativeIds.length||new Set(sourceProbe).size!==sourceProbe.length||sourceProbe.some(id=>!nativeIds.includes(id))||sourceProbe.some(id=>id.startsWith('ifs-short')?typeof probeShort!=='function':id.startsWith('ifs')?typeof probe!=='function':typeof probeNative!=='function')))throw Error('invalid source probe targets');
 if(!Number.isSafeInteger(slot)||slot%(early?300000:HOUR)||early&&slot%HOUR===0||!Number.isSafeInteger(now)||now<slot||now-slot>=HOUR)throw Error('expired or invalid model coordination slot');
 const targets=early?sourceProbe:nativeIds;
 const rows=new Map(),products=early?nativeGroups.filter(p=>targets.includes(p.id)):[...groups.flatMap(g=>g.products),...nativeGroups];
 // One product's transient failure must never abort the remaining checks.
 for(const p of products){
  let state;
  try{const response=await read(p.path,slot);state=response.status===404?{state:'missing'}:response.ok?checkManifest(early&&!p.id.startsWith('ifs')?{...p,lag:0}:p,await response.json(),slot,now):{state:'unavailable',http:response.status};}
  catch{state={state:'unavailable'};}
  rows.set(p.path,state);log({kind:'model-publication',product:p.id,path:p.path,...state});
 }
 const result=[],add=(workflow,target,state)=>{const entry={workflow,target,state};result.push(entry);log({kind:'model-control',...entry});};
 const decisions=new Map();
 for(const g of early?[]:groups){
  // A valid partial point run is usable, but is not complete once a
  // newer publication of the *same* run establishes a longer contiguous
  // hourly horizon. Do not treat an unverified/missing surface as a blocker.
  const extension=g.products.some(p=>{
   if(!p.hourlyPoint)return false;
   const point=rows.get(p.path),surface=rows.get('main/data/'+p.id+'-hourly.meta.json');
   return point?.state==='current'&&surface?.state==='current'&&point.run===surface.run&&Number.isInteger(point.hourlyLead)&&Number.isInteger(surface.hourlyLead)&&surface.hourlyLead>point.hourlyLead;
  });
  if(!extension&&g.products.every(p=>rows.get(p.path).state==='current')){add(g.workflow,null,'already_current');decisions.set(g.workflow,'already_current');continue;}
  if(g.after&&['running','dispatched','unknown_history','failed'].includes(decisions.get(g.after))){add(g.workflow,null,'awaiting_upstream');continue;}
  try{
   const runs=await history(g.workflow);
   if(!runHistoryOK(runs)){add(g.workflow,null,'unknown_history');decisions.set(g.workflow,'unknown_history');continue;}
   if(runs.some(r=>active.has(r.status)&&r.event!=='pull_request')){add(g.workflow,null,'running');decisions.set(g.workflow,'running');continue;}
   // Imports select and validate actual source readiness themselves. A missing
   // manifest is recoverable; no fake data or relaxed acceptance is needed.
   await dispatch(g.workflow,{});add(g.workflow,null,'dispatched');decisions.set(g.workflow,'dispatched');
  }catch{add(g.workflow,null,'failed');decisions.set(g.workflow,'failed');}
 }
 const stale=[];
 // At most four concurrent IFS lane plans, sharing cached source reads in
 // main(). Keep their worst-case network waits independent of one another.
 // Actual dispatch order and existing per-product active-job checks stay unchanged.
 const plans=new Map(await Promise.all(targets.filter(id=>probe&&(id==='ifs'||id==='ifs-de')||probeShort&&(id==='ifs-short'||id==='ifs-short-de')).map(async id=>{
  const short=id.startsWith('ifs-short'),fn=short?planIFSShortReadiness:planIFSNativeReadiness;
  return [id,await fn({id,rows,products:nativeGroups,now,probe:short?probeShort:probe,read:path=>read(path,slot)})];
 })));
 // Optional transport maintenance must never delay a due source import.
 const normalDue=targets.some(id=>plans.has(id)?plans.get(id).due:nativeGroups.filter(p=>p.id===id).some(p=>rows.get(p.path).state!=='current'));
 const bundleRepairs=!early&&repairBundles&&!normalDue?await missingWarningBundles({rows,read,slot,now,log}):new Set(),bundleOnly=new Set();
 for(const id of targets){
  const due=nativeGroups.filter(p=>p.id===id).some(p=>rows.get(p.path).state!=='current'),plan=plans.get(id);
  if(plan){
   log({kind:id.startsWith('ifs-short')?'ifs-short-source-readiness':'ifs-source-readiness',product:id,...plan});
   if(plan.due&&(!early||['native_ready','fallback_ready'].includes(plan.reason)))stale.push(id);else if(bundleRepairs.has(id)){stale.push(id);bundleOnly.add(id)}else add('native-maps.yml',id,(early?['source_pending','source_blocked','native_unknown','fallback_unknown','fallback_manifest_unknown','fallback_already_published','manifest_due']:['source_pending','source_blocked','fallback_already_published']).includes(plan.reason)?plan.reason:'already_current');
  }else if(early){
   const ps=nativeGroups.filter(p=>p.id===id),states=ps.map(p=>rows.get(p.path)?.state);
   if(states.every(s=>s==='current')){add('native-maps.yml',id,'already_current');continue;}
   if(states.some(s=>!['current','behind','missing'].includes(s))){add('native-maps.yml',id,'publication_unknown');continue;}
   let readiness='unknown';try{readiness=await probeNative({id,run:expected({...ps[0],lag:0},slot)});}catch{}
   log({kind:'native-source-readiness',product:id,state:readiness});
   if(readiness==='ready')stale.push(id);else add('native-maps.yml',id,readiness==='pending'?'source_pending':'source_unknown');
  }else if(due)stale.push(id);else if(bundleRepairs.has(id)){stale.push(id);bundleOnly.add(id)}else add('native-maps.yml',id,'already_current');
 }
 if(stale.length){
  try{
   let blocked=null;
   // These retries only read GitHub. Never retry an ambiguous dispatch POST.
   for(let attempt=1;attempt<=3;attempt++){
    let snap;
    try{
     const runs=await history('native-maps.yml');
     if(!runHistoryOK(runs))snap={reason:'unknown_history'};
     else{
      const pending=runs.filter(r=>active.has(r.status)&&r.event!=='pull_request');
      const jobLists=new Map(await Promise.all(pending.filter(r=>(r.status==='in_progress'||pendingScheduledMatrix(r))&&Number.isSafeInteger(r.id)).map(async r=>[r.id,await jobs(r.id).catch(()=>null)])));
      snap=nativeLaneSnapshot(runs,jobLists);
     }
    }catch{snap={reason:'history_unavailable'};}
    if(snap.blocked){blocked=snap.blocked;break;}
    log({kind:'model-lane-read',attempt,reason:snap.reason,runId:snap.runId??null,event:snap.event??null,runStatus:snap.runStatus??null});
    if(attempt<3)await pause(attempt);
   }
   if(!blocked){for(const id of stale)add('native-maps.yml',id,'unknown_active_lanes');}
   else{
    // One targeted matrix dispatch for every due and currently free lane.
    const regular=stale.filter(id=>!blocked.has(id)&&!bundleOnly.has(id));
    const allowedRepair=regular.length===0&&blocked.size<3?stale.filter(id=>!blocked.has(id)&&bundleOnly.has(id)).slice(0,1):[];
    const ready=[...regular,...allowedRepair];
    for(const id of stale.filter(id=>bundleOnly.has(id)&&!blocked.has(id)&&!allowedRepair.includes(id)))add('native-maps.yml',id,'bundle_repair_waiting');
    for(const id of stale.filter(id=>blocked.has(id)))add('native-maps.yml',id,'running');
    if(ready.length){
     try{await dispatch('native-maps.yml',{product:ready[0],products:JSON.stringify(ready),...(ready.some(id=>bundleOnly.has(id))?{bundle_only_products:JSON.stringify(ready.filter(id=>bundleOnly.has(id)))}:{})});for(const id of ready)add('native-maps.yml',id,'dispatched');}
     catch{for(const id of ready)add('native-maps.yml',id,'failed');}
    }
   }
  }catch{for(const id of stale)add('native-maps.yml',id,'failed');}
 }
 return {rows:[...rows],result};
}
async function main(){
 const repo=process.env.GITHUB_REPOSITORY,token=process.env.GH_TOKEN,slot=Date.parse(process.env.MODEL_SLOT_UTC),mode=process.env.MODEL_MODE||'hourly';
 if(!['hourly','source_probe'].includes(mode))throw Error('invalid model coordination mode');
 const sourceProbe=mode==='source_probe'?JSON.parse(process.env.MODEL_PROBE_PRODUCTS||'[]'):null;
 if(repo!==DATA_REPO||!token)throw Error('expected data repository and Actions token');
 const api=async(path,opt={})=>{
  const r=await fetch('https://api.github.com/repos/'+repo+'/actions/'+path,{...opt,signal:AbortSignal.timeout(15000),headers:{Authorization:'Bearer '+token,Accept:'application/vnd.github+json','Content-Type':'application/json'}});
  if(!r.ok)throw Error('GitHub API '+r.status);return r.status===204?null:r.json();
 };
 const indexReads=new Map();
 const readIndex=url=>{if(!indexReads.has(url))indexReads.set(url,(async()=>{const r=await fetch(url,{cache:'no-store',signal:AbortSignal.timeout(10000)});const body=r.ok?await r.text():'';return {status:r.status,ok:r.ok,retryAfter:r.headers.get('Retry-After'),text:async()=>body};})());return indexReads.get(url);};
 const readPublication=publicationReader({repo,token,log:x=>console.log(JSON.stringify(x))});
 const result=await coordinate({slot,now:Date.now(),repairBundles:true,sourceProbe,
  probe:opts=>probeIFSMain({...opts,read:readIndex}),probeShort:opts=>probeIFSShort({...opts,read:readIndex}),
  probeNative:opts=>probeNativeSentinels({...opts,head:url=>fetch(url,{method:'HEAD',cache:'no-store',redirect:'error',signal:AbortSignal.timeout(10000)})}),
  read:readPublication,
  history:async workflow=>sourceProbe!==null?activeWorkflowRuns(api,workflow):(await api('workflows/'+workflow+'/runs?branch=main&per_page=30')).workflow_runs,
  jobs:id=>api('runs/'+id+'/jobs?per_page=100'),
  dispatch:(workflow,inputs)=>api('workflows/'+workflow+'/dispatches',{method:'POST',body:JSON.stringify({ref:'main',inputs})}),
  pause:attempt=>new Promise(resolve=>setTimeout(resolve,3000*attempt)),
  log:x=>console.log(JSON.stringify(x))
 });
 // Dispatch is not evidence of publication. No all-clear while one manifest
 // is missing or behind; the following hourly pass verifies it again.
 const counts=result.rows.reduce((a,[,r])=>(a[r.state]=(a[r.state]||0)+1,a),{});
 console.log('model-hourly-summary '+JSON.stringify(counts));
 if(result.result.some(r=>['failed','unknown_history','unknown_active_lanes'].includes(r.state)))process.exitCode=1;
 // A separate hourly backstop after mandatory model handling. It never
 // changes their denominator, scheduling decisions or recovery status.
 if(sourceProbe===null)await recoverImagery({slot,now:Date.now(),read:readPublication,
  activeRuns:name=>activeWorkflowRuns(api,name),
  recentRuns:async name=>{const r=await api('workflows/'+name+'/runs?branch=main&per_page=10');return r.workflow_runs;},
  dispatch:(name,inputs)=>api('workflows/'+name+'/dispatches',{method:'POST',body:JSON.stringify({ref:'main',inputs})}),
  log:x=>console.log(JSON.stringify(x))
 });
}
if(process.argv[1]&&pathToFileURL(process.argv[1]).href===import.meta.url)await main();
