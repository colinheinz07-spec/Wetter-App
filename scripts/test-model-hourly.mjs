import assert from 'node:assert/strict';
import {groups,nativeGroups,expected,checkManifest,activeNativeProducts,coordinate} from './model-hourly.mjs';
const slot=Date.parse('2026-12-16T10:00:00Z'),products=[...groups.flatMap(g=>g.products),...nativeGroups],byPath=new Map(products.map(p=>[p.path,p]));
assert.equal(new Set(nativeGroups.map(p=>p.id)).size,12);
assert(products.some(p=>p.path==='main/data/aifs-ens-control.meta.json'));
assert(products.some(p=>p.path==='generated-live-ruc/index.json'));
const entry=p=>{const shortNative=p.id.startsWith('ifs-short')&&!p.compact,run=shortNative?Math.floor((slot-6*3600000)/(12*3600000))*12*3600000+6*3600000:expected(p,slot);return {model:({'ifs-short':'IFS','aifs-ens-control':'AIFS-ENS Control'})[p.id.replace(/-de$/,'')]||p.id.replace(/-de$/,'').toUpperCase(),run:new Date(run).toISOString(),generated:new Date(run+60000).toISOString(),maxHour:p.lead,hours:shortNative?Array.from({length:1+90/(p.id.endsWith('-de')?3:6)},(_,i)=>i*(p.id.endsWith('-de')?3:6)):[0,p.lead||1],...(shortNative?{grid:{step:.1}}:{})}};
let dispatched=[],reads=[],logs=[],missing=new Set(),pending=[];
const opts={slot,now:slot+1000,read:async path=>{reads.push(path);return missing.has(path)?{status:404}:{ok:true,json:async()=>entry(byPath.get(path))}},
 history:async workflow=>workflow==='native-maps.yml'?pending:[],
 jobs:async()=>({total_count:2,jobs:[{name:'plan',status:'completed',conclusion:'success'},{name:'import (icon-d2, -de)',status:'in_progress'}]}),
 dispatch:async(workflow,inputs)=>dispatched.push({workflow,inputs}),log:x=>logs.push(x)};
let result=await coordinate(opts);
assert.equal(reads.length,products.length);assert.equal(new Set(reads).size,products.length);
assert.equal(dispatched.length,0);
missing=new Set(['generated-native-icon-d2-de/index.json','generated-native-ifs-de/index.json','main/data/gfs.meta.json']);
pending=[{id:1,status:'in_progress',event:'schedule'}];dispatched=[];
result=await coordinate(opts);
assert.deepEqual(dispatched,[{workflow:'gfs-data.yml',inputs:{}},{workflow:'native-maps.yml',inputs:{product:'ifs-de',products:'["ifs-de"]'}}]);
assert.equal(result.result.find(x=>x.target==='icon-d2-de').state,'running');
assert.equal(result.rows.find(([p])=>p==='main/data/gfs.meta.json')[1].state,'missing');
pending=[];dispatched=[];
await coordinate(opts);
assert.equal(JSON.parse(dispatched.find(x=>x.workflow==='native-maps.yml').inputs.products).length,2);
assert.equal(activeNativeProducts([{id:1,status:'queued',event:'schedule'}],new Map()),null);
await assert.rejects(coordinate({...opts,now:slot+3600000}),/expired/);
const p=products.find(p=>p.id==='ifs-de');
assert.equal(checkManifest(p,{...entry(p),run:'2026-12-15T00:00:00Z'},slot,slot+1000).state,'behind');
console.log('PASS every configured publication checked each hour; fresh skips, missing recovery, targeted batch, independent active lane, expired slot');

// A scheduled import appears first as queued, then with only its planning
// job, then with IFS-DE queued behind an existing IFS-DE import. The
// unrelated AIFS job can be dispatched once the matrix is visible.
missing=new Set(['generated-native-ifs-de/index.json','generated-native-aifs/index.json']);
let polls=0,pauses=[];
dispatched=[];logs=[];
const overlap={...opts,history:async name=>name==='native-maps.yml'?
  (++polls===1?[{id:2,status:'queued',event:'schedule'}]:[{id:1,status:'in_progress',event:'workflow_dispatch'},{id:2,status:'in_progress',event:'schedule'}]):[],
 jobs:async id=>{const plan={name:'plan',status:'completed',conclusion:'success'};
  const lane={name:'import (ifs, -de)',status:id===1?'in_progress':'queued'};
  const list=id===2&&polls===2?[plan]:[plan,lane];
  return {total_count:list.length,jobs:list};},
 pause:async n=>pauses.push(n)};
result=await coordinate(overlap);
assert.deepEqual(pauses,[1,2]);
assert.deepEqual(logs.filter(x=>x.kind==='model-lane-read').map(x=>x.reason),['run_not_started','matrix_not_visible']);
assert.equal(result.result.find(x=>x.target==='ifs-de').state,'running');
assert.deepEqual(dispatched,[{workflow:'native-maps.yml',inputs:{product:'aifs',products:'["aifs"]'}}]);
dispatched=[];pauses=[];
result=await coordinate({...overlap,history:async name=>name==='native-maps.yml'?[{id:3,status:'in_progress',event:'schedule'}]:[],jobs:async()=>{throw Error('timeout')}});
assert.deepEqual(pauses,[1,2]);
assert.equal(result.result.find(x=>x.target==='ifs-de').state,'unknown_active_lanes');
assert.deepEqual(dispatched,[]);
console.log('PASS bounded read recovery with scheduled overlap, no duplicate imports, safe stop on failed reads');


// IFS-main producer ceiling is 19h, reached before the nominal 10h lag.
// Both compact and native products must become due immediately without
// moving the expected schedule or relaxing any freshness thresholds.
const oldIFSRun=Date.parse('2026-12-22T00:00:00Z'), nineteen=oldIFSRun+19*3600000;
const mainIFS=products.filter(p=>p.id==='ifs'||p.id==='ifs-de');
assert.equal(mainIFS.length,4);
for(const p of mainIFS){
 const old={...entry(p),run:new Date(oldIFSRun).toISOString(),generated:new Date(oldIFSRun+60000).toISOString()};
 assert.equal(expected(p,nineteen),oldIFSRun);
 assert.equal(checkManifest(p,old,nineteen,nineteen).state,'current');
 assert.equal(checkManifest(p,old,nineteen,nineteen+1).state,'behind');
 const next={...old,run:'2026-12-22T12:00:00Z',generated:'2026-12-22T18:00:00Z'};
 assert.equal(checkManifest(p,next,nineteen,nineteen+1).state,'current');
}
const shortIFS=products.filter(p=>p.id==='ifs-short'||p.id==='ifs-short-de');
for(const p of shortIFS){
 const previous={...entry(p),run:'2026-12-22T06:00:00Z',generated:'2026-12-22T07:00:00Z'};
 assert.equal(checkManifest(p,previous,nineteen,nineteen+1).state,'current');
 if(!p.compact){const oldRun=Date.parse(previous.run),limit=oldRun+16*3600000;assert.equal(checkManifest(p,previous,limit,limit).state,'current');assert.equal(checkManifest(p,previous,limit,limit+1).state,'behind');}
}
console.log('PASS IFS main 19h ceiling triggers independent recovery without schedule change');

// Optional repair uses the existing product lane, never treats a 429 as absence.
const {missingWarningBundles}=await import('./model-hourly.mjs');
const primary='generated-native-icon-d2-de/';
const repairRows=new Map([[primary+'index.json',{run:new Date(slot-3600000).toISOString(),generated:new Date(slot-60000).toISOString()}]]);
const repairEntry=repairRows.get(primary+'index.json');
for(const [indexStatus,markerStatus,marker,expect] of [[404,404,null,1],[429,404,null,0],[404,429,null,0],[404,200,{schema:1,reason:'size_budget',...repairEntry},0],[200,404,null,0]]){
 const read=async p=>p===primary+'warning-bundle/index.json'?{status:indexStatus,ok:indexStatus===200}:p===primary+'warning-bundle/unavailable.json'?{status:markerStatus,ok:markerStatus===200,json:async()=>marker}:{status:404,ok:false};
 const result=await missingWarningBundles({rows:repairRows,read,slot,now:slot+1000});assert.equal(result.size,expect);
}
const repairPaths=new Set(['generated-native-icon-d2-de','generated-native-icon-eu-de','generated-native-gfs-de']);
let regularMissing=false;
const repairOpts={...opts,now:slot+1000,repairBundles:true,history:async()=>[],read:async path=>{
 if(path.endsWith('/warning-bundle/index.json'))return {status:repairPaths.has(path.split('/')[0])?404:200,ok:!repairPaths.has(path.split('/')[0])};
 if(path.endsWith('/warning-bundle/unavailable.json')||path.includes('fallback-de/'))return {status:404,ok:false};
 if(regularMissing&&path==='generated-native-ifs-de/index.json')return {status:404,ok:false};
 return {ok:true,status:200,json:async()=>entry(byPath.get(path))};
}};
dispatched=[];let repair=await coordinate(repairOpts);
assert.equal(dispatched.length,1);assert.deepEqual(dispatched[0],{workflow:'native-maps.yml',inputs:{product:'icon-d2-de',products:'["icon-d2-de"]',bundle_only_products:'["icon-d2-de"]'}});
assert.equal(repair.result.filter(r=>r.state==='bundle_repair_waiting').length,2);
regularMissing=true;dispatched=[];await coordinate(repairOpts);
assert.deepEqual(dispatched,[{workflow:'native-maps.yml',inputs:{product:'ifs-de',products:'["ifs-de"]'}}]);
console.log('PASS confirmed bundle absence, unknown/429, size-budget marker, one repair-only lane and normal import priority');

// Real 26 Dec 21:02 UTC coordinator 52007930486 blocked all due lanes
// on scheduled run 52001913820, status pending. Its successful plan
// selected exactly the IFS pair, global lane completed, regional queued
// behind running 52001158750. Treat only that known complete matrix as
// independent lanes, not a fully unknown pending run.
const planOK={name:'plan',status:'completed',conclusion:'success'};
const globalDone={name:'import (ifs)',status:'completed',conclusion:'success'};
const regionalPending={name:'import (ifs, -de)',status:'pending',conclusion:null};
const run20={id:52001158750,event:'workflow_dispatch',status:'in_progress'};
const queued20={id:52001913820,event:'schedule',status:'pending'};
const currentJobs=[planOK,globalDone,{name:'import (ifs, -de)',status:'in_progress'}, {name:'import (icon-d2)',status:'completed'},{name:'import (icon-d2, -de)',status:'completed'}];
const waitingJobs=[planOK,globalDone,regionalPending];
const packJobs=jobs=>({total_count:jobs.length,jobs});
const exactJobs=new Map([[run20.id,packJobs(currentJobs)],[queued20.id,packJobs(waitingJobs)]]);
assert.deepEqual([...activeNativeProducts([run20,queued20],exactJobs)],['ifs-de']);
for(const list of [[planOK],[planOK,regionalPending],[planOK,globalDone,{...regionalPending,status:'completed'}],[planOK,globalDone,regionalPending,regionalPending],[{...planOK,conclusion:'failure'},globalDone,regionalPending],[planOK,globalDone,{...regionalPending,name:'unknown lane'}]]){
 assert.equal(activeNativeProducts([queued20],new Map([[queued20.id,packJobs(list)]])),null,'unknown/incomplete pending matrix must block');
}
assert.equal(activeNativeProducts([queued20],new Map([[queued20.id,{...packJobs(waitingJobs),total_count:4}]])),null);
assert.equal(activeNativeProducts([{...queued20,event:'workflow_dispatch'}],exactJobs),null);
assert.deepEqual([...activeNativeProducts([{...queued20,id:4}],new Map([[4,packJobs([planOK,{name:'import (gfs, -de)',status:'pending'}])]]))],['gfs-de']);
missing=new Set(['generated-native-ifs-de/index.json','generated-native-icon-eu/index.json','generated-native-icon-eu-de/index.json']);
dispatched=[];let jobReads=[];
result=await coordinate({...opts,history:async name=>name==='native-maps.yml'?[run20,queued20]:[],jobs:async id=>{jobReads.push(id);return exactJobs.get(id);}});
assert.equal(result.result.find(x=>x.target==='ifs-de').state,'running');
assert.deepEqual(dispatched,[{workflow:'native-maps.yml',inputs:{product:'icon-eu',products:'["icon-eu","icon-eu-de"]'}}]);
assert.deepEqual(jobReads,[run20.id,queued20.id]);
console.log('PASS actual scheduled pending IFS-DE matrix: unrelated EU lanes free, missing/duplicate/unplanned job lists fail closed');

// Real 26 Dec 23:02 coordinator dispatched hourly ICON surface, then skipped
// the independent point product as awaiting_upstream. The upstream jobs
// completed, but no follow-up workflow was created and 21Z point tiles were
// still 18Z at 23:45. Native points select and validate DWD source directly,
// and the previous-manifest guard prevents a later workflow_run from
// rebuilding the same complete generation. Never block a free point lane
// due to a separate hourly surface job.
missing=new Set(['main/data/icon-d2-hourly.meta.json','generated-points-icon-d2/point-index.json']);dispatched=[];
result=await coordinate({...opts,history:async()=>[]});
assert.deepEqual(dispatched,[{workflow:'icon-hourly.yml',inputs:{}},{workflow:'native-points.yml',inputs:{}}]);
assert.equal(result.result.find(x=>x.workflow==='native-points.yml').state,'dispatched');
dispatched=[];
result=await coordinate({...opts,history:async workflow=>workflow==='icon-hourly.yml'?[{id:52022044304,status:'in_progress',event:'workflow_dispatch'}]:[]});
assert.deepEqual(dispatched,[{workflow:'native-points.yml',inputs:{}}]);
dispatched=[];
result=await coordinate({...opts,history:async workflow=>workflow==='native-points.yml'?[{id:52008217297,status:'queued',event:'schedule'}]:[]});
assert.deepEqual(dispatched,[{workflow:'icon-hourly.yml',inputs:{}}]);
assert.equal(result.result.find(x=>x.workflow==='native-points.yml').state,'running');
dispatched=[];
missing=new Set(['main/data/icon-d2-hourly.meta.json']);
result=await coordinate({...opts,history:async()=>[]});
assert.deepEqual(dispatched,[{workflow:'icon-hourly.yml',inputs:{}}]);
console.log('PASS independent ICON point lane recovers regardless of upstream dispatch, active points and already-published points remain untouched');

// Actual DWD intermediate EU 21Z was selected and published by the 27 Dec
// 00:02 independent native-point import with 49 complete hourly frames. The
// existing hourly producer also explicitly opts into these 3h EU runs. Detect
// stale 18Z short products at 00Z without demanding 120h from an intermediate run.
const euSlot=Date.parse('2026-12-27T00:00:00Z'),eu21=Date.parse('2026-12-26T21:00:00Z'),eu18=Date.parse('2026-12-26T18:00:00Z');
for(const path of ['main/data/icon-eu-hourly.meta.json','generated-points-icon-eu/point-index.json']){
 const p=byPath.get(path);assert.equal(expected(p,euSlot),eu21);
 const m={model:'ICON-EU',run:new Date(eu18).toISOString(),generated:'2026-12-26T22:00:00Z',maxHour:48,hours:Array.from({length:49},(_,i)=>i)};
 assert.equal(checkManifest(p,m,euSlot,euSlot).state,'behind');
 const newer={...m,run:new Date(eu21).toISOString(),generated:'2026-12-26T23:59:00Z'};
 assert.equal(checkManifest(p,newer,euSlot,euSlot).state,'current');
 assert.equal(checkManifest(p,{...newer,maxHour:26,hours:Array.from({length:27},(_,i)=>i)},euSlot,euSlot).state,'behind');
}
for(const path of ['main/data/icon-eu.meta.json','generated-native-icon-eu/index.json','generated-native-icon-eu-de/index.json']){
 const p=byPath.get(path);assert.equal(expected(p,euSlot),eu18);assert.equal(p.lead,120);
 assert.equal(checkManifest(p,{model:'ICON-EU',run:new Date(eu18).toISOString(),generated:'2026-12-26T22:00:00Z',maxHour:120,hours:[0,120]},euSlot,euSlot).state,'current');
}
console.log('PASS actual EU 21Z intermediate hourly/point cadence, unchanged six-hour 120h full-run products, insufficient coverage remains behind');

// Real Dec31 06Z point +41; surface published same run +48 at 08:04Z.
const pointPath='generated-points-icon-d2/point-index.json',surfacePath='main/data/icon-d2-hourly.meta.json';
const hslot=Date.parse('2026-12-31T09:00:00Z'),run='2026-12-31T06:00:00+00:00';
const point41={model:'ICON-D2',run,generated:'2026-12-31T07:03:50Z',hours:Array.from({length:42},(_,i)=>i)};
const surface48={model:'ICON-D2',run,generated:'2026-12-31T08:04:16.714130Z',maxHour:48};
assert.equal(checkManifest(byPath.get(pointPath),point41,hslot,hslot).hourlyLead,41);
assert.equal(checkManifest(byPath.get(surfacePath),surface48,hslot,hslot).hourlyLead,48);
// Retain the original suite's stable clock for an isolated control, then
// reproduce the exact actual relative coverage with matching UTC timestamps.
const pointRun=entry(byPath.get(pointPath)).run,pointBuilt=entry(byPath.get(pointPath)).generated;
const p41={...point41,run:pointRun,generated:pointBuilt},s48={...surface48,run:pointRun,generated:pointBuilt};
const cases=[
 [p41,s48,[],true],
 [{...p41,hours:Array.from({length:49},(_,i)=>i)},s48,[],false],
 [p41,{...s48,maxHour:41},[],false],
 [p41,s48,[{id:52920410873,status:'in_progress',event:'workflow_dispatch'}],false],
 [p41,{...s48,run:new Date(Date.parse(pointRun)+3*3600000).toISOString(),generated:new Date(Date.parse(pointBuilt)+3*3600000).toISOString()},[],false],
 [p41,{...s48,maxHour:49},[],false]
];
for(const [p,s,jobs,want] of cases){
 dispatched=[];pending=[];missing=new Set();
 await coordinate({...opts,history:async name=>name==='native-points.yml'?jobs:[],read:async path=>({ok:true,json:async()=>path===pointPath?p:path===surfacePath?s:entry(byPath.get(path))})});
 assert.equal(dispatched.some(x=>x.workflow==='native-points.yml'),want);
}
console.log('PASS same-cycle hourly point extension, no duplicate, active job or invalid horizon dispatch');
