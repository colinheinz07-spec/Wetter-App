import assert from 'node:assert/strict';
import {coordinate,probeIFSShort} from './model-hourly.mjs';
const slot=Date.parse('2026-12-26T02:40:00Z'),cycle=Date.parse('2026-12-25T18:00:00Z'),old=Date.parse('2026-12-25T06:00:00Z'),iso=x=>new Date(x).toISOString();let dispatches=[],reads=[],probes=[],histories=[],sourceState='ready',coarseState='pending',current=false,blocked=false,unknown=false;
function row(regional){let run=current?cycle:old,lead=regional?144:90,stride=regional?3:6;return{model:'IFS',run:iso(run),generated:iso(run+3600000),grid:{step:.1},hours:Array.from({length:lead/stride+1},(_,i)=>i*stride)}}
function args(targets=['ifs-short','ifs-short-de']){return{slot,now:slot+1000,sourceProbe:targets,read:async p=>{reads.push(p);return{ok:true,status:200,json:async()=>row(p.includes('-de'))}},probeShort:async q=>{probes.push(q);return q.resolution===.1?sourceState:coarseState},history:async w=>{histories.push(w);return unknown?[{id:2,status:'queued',event:'workflow_dispatch'}]:blocked?[{id:1,status:'in_progress',event:'workflow_dispatch'}]:[]},jobs:async()=>({total_count:2,jobs:[{name:'plan',status:'completed',conclusion:'success'},{name:'import (ifs-short)',status:'in_progress'}]}),dispatch:async(w,input)=>dispatches.push({w,input})}}
await coordinate(args());assert(dispatches.length===1&&JSON.parse(dispatches[0].input.products).length===2);assert(reads.length===3&&reads.every(p=>p.includes('ifs-short'))&&histories.every(w=>w==='native-maps.yml'));assert(probes.length===2&&probes.every(p=>p.resolution===.1&&p.lead===90&&p.run===cycle));
for(const state of ['unknown','pending']){dispatches=[];reads=[];probes=[];sourceState=state;await coordinate(args());assert.equal(dispatches.length,0);assert(reads.length>=3&&probes.filter(p=>p.resolution===.1).length===2);if(state==='unknown')assert(probes.every(p=>p.resolution===.1));else assert.equal(probes.filter(p=>p.resolution===.25).length,2);}
sourceState='ready';current=true;await coordinate(args());assert.equal(dispatches.length,0);current=false;blocked=true;await coordinate(args());assert.deepEqual(JSON.parse(dispatches[0].input.products),['ifs-short-de']);
blocked=false;unknown=true;dispatches=[];await coordinate(args());assert.equal(dispatches.length,0);unknown=false;
for(const t of [[],['ifs'],['ifs-short','ifs-short'],['gfs']])await assert.rejects(coordinate(args(t)));
await assert.rejects(coordinate({...args(),now:slot+3600000}));await assert.rejects(coordinate({...args(),sourceProbe:null}));await assert.rejects(coordinate({...args(),probeShort:null}));await assert.rejects(coordinate({...args(),slot:slot-2400000}));await coordinate({...args(),now:slot+900000});assert.equal(dispatches.length,1);
function read({bad=null,misfield=null,status=null}={}){return async u=>{let match=/-([0-9]+)h-oper-fc-([a-z]+).index$/.exec(u),h=+match[1],s=match[2];if(status&&status[0]===h&&status[1]===s)return{status:status[2],ok:status[2]===200};let names=s==='pl'?['t']:['2t','2d','msl','tcc','10u','10v',...(h===0?[]:['tp'])];if(misfield&&h===misfield[0]&&s===misfield[1])names=names.filter(x=>x!==misfield[2]);let rows=names.map((p,i)=>({_offset:i*100,_length:bad&&bad[0]===h&&bad[1]===s?0:100,levtype:s,param:p}));return{status:200,ok:true,text:async()=>rows.map(JSON.stringify).join('\n')}}}
const probe=(lead,opts)=>probeIFSShort({run:cycle,lead,resolution:.1,read:read(opts)});
assert.equal(await probe(90,{}),'ready');assert.equal(await probe(144,{misfield:[144,'sfc','tp']}),'pending');assert.equal(await probe(90,{bad:[90,'pl']}),'unknown');assert.equal(await probe(90,{status:[90,'pl',429]}),'unknown');assert.equal(await probe(90,{status:[90,'pl',404]}),'pending');console.log('PASS targeted early coordinator + actual inventory decisions; unknown source/lane closed, delay and hour identity');
// In early source mode, the regular IFS main and short fallback planner both
// recheck actual source readiness; unknown, already published, and active lanes
// never dispatch. All of these cases precede nominal hourly readiness lag.
const H=3600000,mainCycle=Date.parse('2026-12-26T00:00:00Z'),shortCycle=mainCycle-6*H,earlySlot=mainCycle+2*H+5*60000;
const targetNames=['ifs','ifs-de','ifs-short','ifs-short-de'];
const hours=(id,lead)=>id==='ifs-de'?[...Array.from({length:49},(_,i)=>i*3),...Array.from({length:36},(_,i)=>150+i*6)]:Array.from({length:lead/(id.endsWith('-de')?3:6)+1},(_,i)=>i*(id.endsWith('-de')?3:6));
const make=(id,point,coarse,latest)=>{const short=id.includes('short'),c=(short?shortCycle:mainCycle)-(latest?0:12*H),h=short?(id.endsWith('-de')?144:90):id.endsWith('-de')?360:240;return{schema:point?3:2,model:'IFS',run:iso(c),generated:iso(c+H),grid:{step:coarse?.25:.1},hours:hours(id,h),...(coarse?{sourceProduct:id.replace(/(-de)?$/,(_m,de)=>'-fallback'+(de||'')),sourceResolutionDegrees:.25}:{})}};
let nativeState='pending',fallbackState='ready',haveCoarse=false,haveNative=false,blockedMain=false,historyUnknown=false,started=[];
const actualProbe=async x=>x.resolution===.1?nativeState:fallbackState;
const allArgs=()=>({slot:earlySlot,now:earlySlot+1000,sourceProbe:targetNames,probe:actualProbe,probeShort:actualProbe,read:async path=>{const coarse=path.includes('-fallback'),point=path.endsWith('point-index.json');const id=path.replace('generated-native-','').split('/')[0].replace('-fallback','');assert(targetNames.includes(id));if(coarse&&!haveCoarse)return{status:404};return{status:200,ok:true,json:async()=>make(id,point,coarse,coarse||haveNative)}},history:async name=>{assert.equal(name,'native-maps.yml');return historyUnknown?[{id:2,status:'queued',event:'workflow_dispatch'}]:blockedMain?[{id:1,status:'in_progress',event:'workflow_dispatch'}]:[]},jobs:async()=>({total_count:2,jobs:[{name:'plan',status:'completed',conclusion:'success'},{name:'import (ifs, -de)',status:'in_progress'}]}),dispatch:async(w,input)=>started.push({w,input})});
await coordinate(allArgs());assert.deepEqual(JSON.parse(started[0].input.products),targetNames);
started=[];haveCoarse=true;await coordinate(allArgs());assert.equal(started.length,0);
nativeState='ready';blockedMain=true;await coordinate(allArgs());assert.deepEqual(JSON.parse(started[0].input.products),targetNames.filter(id=>id!=='ifs-de'));
started=[];blockedMain=false;haveNative=true;await coordinate(allArgs());assert.equal(started.length,0);
haveNative=false;nativeState='unknown';haveCoarse=false;await coordinate(allArgs());assert.equal(started.length,0);
nativeState='pending';fallbackState='unknown';await coordinate(allArgs());assert.equal(started.length,0);
nativeState='ready';historyUnknown=true;await coordinate(allArgs());assert.equal(started.length,0);
console.log('PASS four IFS native/fallback recovery lanes, timely upgrade, unknown closed, no unrelated dispatch');
const {activeWorkflowRuns}=await import('./model-hourly.mjs');let queries=[];
const envelope=async q=>{queries.push(q);const status=new URL('https://x/'+q).searchParams.get('status');const runs=status==='queued'?[{id:4,status:'queued',created_at:'2026-12-25T01:00:00Z'}]:[];return {total_count:runs.length,workflow_runs:runs}};
assert.equal((await activeWorkflowRuns(envelope,'native-maps.yml'))[0].id,4);assert.equal(queries.length,5);
await assert.rejects(activeWorkflowRuns(async()=>({total_count:101,workflow_runs:[]}), 'native-maps.yml'));
await assert.rejects(activeWorkflowRuns(async()=>({total_count:1,workflow_runs:[{id:1,status:'unknown',created_at:'2026-12-25T01:00:00Z'}]}),'native-maps.yml'));
console.log('PASS source mode uses complete active workflow inventory; older queued run retained; incomplete closed');
