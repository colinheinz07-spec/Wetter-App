import assert from 'node:assert/strict';
import {groups,nativeGroups,expected,checkManifest,activeNativeProducts,coordinate} from './model-hourly.mjs';
const slot=Date.parse('2026-12-16T10:00:00Z'),products=[...groups.flatMap(g=>g.products),...nativeGroups],byPath=new Map(products.map(p=>[p.path,p]));
assert.equal(new Set(nativeGroups.map(p=>p.id)).size,12);
assert(products.some(p=>p.path==='main/data/aifs-ens-control.meta.json'));
assert(products.some(p=>p.path==='generated-live-ruc/index.json'));
const entry=p=>({model:({'ifs-short':'IFS','aifs-ens-control':'AIFS-ENS Control'})[p.id.replace(/-de$/,'')]||p.id.replace(/-de$/,'').toUpperCase(),run:new Date(expected(p,slot)).toISOString(),generated:new Date(expected(p,slot)+60000).toISOString(),maxHour:p.lead,hours:[0,p.lead||1]});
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
