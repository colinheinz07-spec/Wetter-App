import {pathToFileURL} from 'node:url';
const HOUR=3600000, active=new Set(['queued','in_progress','waiting','pending','requested']);
export const DATA_REPO='colinheinz07-spec/Wetter-App';
const compact=(id,cadence,lag,lead,offset=0)=>({id,path:'main/data/'+id+'.meta.json',cadence,lag,lead,offset,compact:true});
const native=(id,cadence,lag,lead,offset=0,files=['index.json'])=>files.map(file=>({id,path:'generated-native-'+id+'/'+file,cadence,lag,lead,offset}));
const point=(id,cadence,lag)=>({id,path:'generated-points-'+id+'/point-index.json',cadence,lag,lead:27});
const hourly=(id,cadence,lag)=>({...compact(id,cadence,lag,27),path:'main/data/'+id+'-hourly.meta.json'});
export const groups=[
 {workflow:'icon-data.yml',products:[compact('icon-d2',3,2,48),compact('icon-eu',6,3,120)]},
 {workflow:'icon-hourly.yml',products:[hourly('icon-d2',3,2),hourly('icon-eu',6,3)]},
 {workflow:'native-points.yml',after:'icon-hourly.yml',products:[point('icon-d2',3,2),point('icon-eu',6,3)]},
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
 return {state:(!product.analysis&&(!Number.isInteger(lead)||lead<product.lead))||run<target||expiredMainIFS?'behind':'current',run:d.run,generated:d.generated,expected:new Date(target).toISOString()};
}
function nativeLaneSnapshot(runs,jobLists){
 const blocked=new Set();
 for(const r of runs.filter(x=>active.has(x.status)&&x.event!=='pull_request')){
  const unknown=reason=>({blocked:null,reason,runId:Number.isSafeInteger(r.id)?r.id:null,event:r.event,runStatus:r.status});
  if(!Number.isSafeInteger(r.id))return unknown('invalid_run_id');
  if(r.status!=='in_progress')return unknown('run_not_started');
  const list=jobLists.get(r.id);
  if(!list)return unknown('missing_job_list');
  if(!Array.isArray(list.jobs)||list.total_count!==list.jobs.length)return unknown('incomplete_job_list');
  const plans=list.jobs.filter(j=>j.name==='plan');
  if(plans.length!==1||plans[0].conclusion!=='success'||plans[0].status!=='completed')return unknown('plan_not_confirmed');
  const lanes=list.jobs.filter(j=>j.name!=='plan');
  if(!lanes.length)return unknown('matrix_not_visible');
  for(const j of lanes){
   const match=/^import \(([^,()]+)(?:,\s*(-de))?\)$/.exec(j.name);
   const id=match&&match[1]+(match[2]||'');
   if(!nativeIds.includes(id))return unknown('unexpected_matrix_job');
   if(!(active.has(j.status)||j.status==='completed'))return unknown('unexpected_job_status');
   if(active.has(j.status))blocked.add(id);
  }

 }
 return {blocked};
}
export function activeNativeProducts(runs,jobLists){return nativeLaneSnapshot(runs,jobLists).blocked;}
const runHistoryOK=runs=>Array.isArray(runs)&&runs.every(r=>active.has(r.status)||r.status==='completed');
export async function coordinate({slot,now,read,history,jobs,dispatch,log=()=>{},pause=async()=>{}}){
 if(!Number.isFinite(slot)||slot%HOUR||now<slot||now-slot>=HOUR)throw Error('expired or invalid hourly slot');
 const rows=new Map(),products=[...groups.flatMap(g=>g.products),...nativeGroups];
 // One product's transient failure must never abort the remaining checks.
 for(const p of products){
  let state;
  try{const response=await read(p.path,slot);state=response.status===404?{state:'missing'}:response.ok?checkManifest(p,await response.json(),slot,now):{state:'unavailable',http:response.status};}
  catch{state={state:'unavailable'};}
  rows.set(p.path,state);log({kind:'model-publication',product:p.id,path:p.path,...state});
 }
 const result=[],add=(workflow,target,state)=>{const entry={workflow,target,state};result.push(entry);log({kind:'model-control',...entry});};
 const decisions=new Map();
 for(const g of groups){
  if(g.products.every(p=>rows.get(p.path).state==='current')){add(g.workflow,null,'already_current');decisions.set(g.workflow,'already_current');continue;}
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
 const stale=nativeIds.filter(id=>nativeGroups.filter(p=>p.id===id).some(p=>rows.get(p.path).state!=='current'));
 for(const id of nativeIds.filter(id=>!stale.includes(id)))add('native-maps.yml',id,'already_current');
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
      const jobLists=new Map(await Promise.all(pending.filter(r=>r.status==='in_progress'&&Number.isSafeInteger(r.id)).map(async r=>[r.id,await jobs(r.id).catch(()=>null)])));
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
    const ready=stale.filter(id=>!blocked.has(id));
    for(const id of stale.filter(id=>blocked.has(id)))add('native-maps.yml',id,'running');
    if(ready.length){
     try{await dispatch('native-maps.yml',{product:ready[0],products:JSON.stringify(ready)});for(const id of ready)add('native-maps.yml',id,'dispatched');}
     catch{for(const id of ready)add('native-maps.yml',id,'failed');}
    }
   }
  }catch{for(const id of stale)add('native-maps.yml',id,'failed');}
 }
 return {rows:[...rows],result};
}
async function main(){
 const repo=process.env.GITHUB_REPOSITORY,token=process.env.GH_TOKEN,slot=Date.parse(process.env.MODEL_SLOT_UTC);
 if(repo!==DATA_REPO||!token)throw Error('expected data repository and Actions token');
 const api=async(path,opt={})=>{
  const r=await fetch('https://api.github.com/repos/'+repo+'/actions/'+path,{...opt,signal:AbortSignal.timeout(15000),headers:{Authorization:'Bearer '+token,Accept:'application/vnd.github+json','Content-Type':'application/json'}});
  if(!r.ok)throw Error('GitHub API '+r.status);return r.status===204?null:r.json();
 };
 const result=await coordinate({slot,now:Date.now(),
  read:(path,t)=>fetch('https://raw.githubusercontent.com/'+repo+'/'+path+'?hourly='+t,{cache:'no-store',signal:AbortSignal.timeout(10000)}),
  history:async workflow=>(await api('workflows/'+workflow+'/runs?branch=main&per_page=30')).workflow_runs,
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
}
if(process.argv[1]&&pathToFileURL(process.argv[1]).href===import.meta.url)await main();
