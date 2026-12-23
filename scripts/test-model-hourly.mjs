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
