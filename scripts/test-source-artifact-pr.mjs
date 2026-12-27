// Synthetic test-only wrapper for the same-run PR artifact proof.
// Not imported by coordinator. The outer schema cannot enter production.
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {readFileSync,writeFileSync,mkdirSync} from 'node:fs';
import {join} from 'node:path';
import {readControlArtifact,sourceControlPlan,sourceImportPreflight} from './model-source-control-contract.mjs';
const T=300000,H=3600000,PRIOR='20e74433f6bd32e0d4cdfa348b72247b27ff2bb6';
const event=JSON.parse(readFileSync(process.env.GITHUB_EVENT_PATH,'utf8'));
assert.equal(process.env.GITHUB_REPOSITORY,'colinheinz07-spec/Wetter-App');assert.equal(process.env.GITHUB_EVENT_NAME,'pull_request');assert.equal(process.env.GITHUB_RUN_ATTEMPT,'1');assert.equal(event.action,'synchronize');assert.equal(event.before,PRIOR);assert.equal(event.number,48);assert.equal(event.pull_request.head.ref,'dot/source-control-inventory-state-contract-20261227');assert.equal(event.pull_request.head.repo.id,1458747417);
const runId=Number(process.env.GITHUB_RUN_ID),head=event.pull_request.head.sha;
assert.ok(Number.isSafeInteger(runId)&&runId>0&&/^[a-f0-9]{40}$/.test(head));
const folder=join(process.env.RUNNER_TEMP,'wetternah-artifact-proof');
const mode=process.argv[2];
if(mode==='prepare'){
 const slot=Math.floor((Date.now()-H)/H)*H+T,now=slot+1000, priorSlot=slot-T,priorRun=sourceControlPlan(slot).lanes.find(x=>x.key==='native-maps.yml/ifs-de').candidateRun;
 const inventoryDigest=createHash('sha256').update('synthetic test-only source fixture').digest('hex');
 const attempt={lane:'native-maps.yml/ifs-de',run:priorRun,resolution:'0.1',lead:360,inventoryDigest,stage:'reserved',attemptedAt:priorSlot+1000,runId:null,retryNotBefore:null};
 // Synthetic previous hour +5 minute slot avoids exact cycle rollover.
 assert.ok(attempt.run<=attempt.attemptedAt);
 const state={schema:1,owner:'colinheinz07-spec/Wetter-App',workflow:'model-hourly.yml',runId,slot:priorSlot,createdAt:Math.max(priorSlot+1000,attempt.attemptedAt),cooldown:{DWD:null,ECMWF:null,NOAA:null},attempts:[attempt]};
 const wrap=(kind,state)=>({schema:'wetternah-transport-proof-v1',testOnly:true,kind,runId,head,state});
 mkdirSync(folder,{recursive:false});
 for(const [kind,v] of [['intent',wrap('intent',state)],['result',wrap('result',{...state,cooldown:{...state.cooldown,ECMWF:now+H},attempts:[{...attempt,stage:'post_ambiguous'}]})]]){
  const b=JSON.stringify(v);assert.ok(Buffer.byteLength(b)<=1024);
  writeFileSync(join(folder,kind+'.json'),b,{flag:'wx'});
  console.log('Prepared test-only',kind,Buffer.byteLength(b),'bytes');
 }
}else if(mode==='verify'){
 const read=kind=>JSON.parse(readFileSync(join(folder,'downloaded-'+kind+'.json'),'utf8'));
 const i=read('intent'),r=read('result');
 for(const [kind,x] of [['intent',i],['result',r]]){
  assert.equal(x.schema,'wetternah-transport-proof-v1');assert.equal(x.testOnly,true);assert.equal(x.kind,kind);assert.equal(x.runId,runId);assert.equal(x.head,head);
 }
 const slot=i.state.slot+T,now=slot+1000,prior=a=>({bytes:JSON.stringify(a),trustedRunId:runId});
 assert.equal(readControlArtifact({...prior(i),slot,now}).state,'state_invalid','test outer payload must never be accepted in production');
 assert.equal(readControlArtifact({...prior(r),slot,now}).state,'state_invalid');
 const lane=sourceControlPlan(slot).lanes.find(x=>x.key==='native-maps.yml/ifs-de');
 const e={lane:lane.key,run:lane.candidateRun,resolution:'0.1',lead:360,objects:7,digest:i.state.attempts[0].inventoryDigest};
 const args={slot,now,laneKey:lane.key,resolution:'0.1',lead:360,manifestState:'behind',activeLanes:new Set(),expectedInventory:e,observedInventory:{...e,state:'complete_inventory',checkedAt:now}};
 const decision=state=>sourceImportPreflight({...args,priorArtifact:state?prior(state):null}).state;
 assert.equal(decision(null),'state_unavailable');
 assert.equal(decision(i.state),'same_generation_unresolved','lost result must preserve intent reservation');
 assert.equal(decision(r.state),'provider_backoff','future provider cooldown retained');
 assert.equal(decision({...r.state,cooldown:{...r.state.cooldown,ECMWF:null}}),'same_generation_unresolved','ambiguous POST remains held');
 assert.equal(decision({...i.state,attempts:[...i.state.attempts,...i.state.attempts]}),'state_invalid');
 assert.equal(readControlArtifact({...prior(i.state),trustedRunId:runId+1,slot,now}).state,'state_invalid');
 console.log('PASS downloaded test payload replay: outer schema rejected, lost result/duplicate/future cooldown/ambiguous state fail closed');
}else throw Error('unknown test mode');
