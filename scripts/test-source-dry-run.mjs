import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {sourceControlPlan} from './model-source-control-contract.mjs';
import {indexAndObject} from './paired-source-metadata.mjs';
import {readProgressArtifact,makeProgressArtifact,openSharedProgress,addCheckedMetadata,finishSharedProgress,progressHas,expectedIdentity,PROGRESS_LIMITS} from './source-progress-ledger.mjs';
import {dryRunPlan,dryRunMetadata} from './source-dry-run.mjs';
const T=300000,H=3600000,slot=Date.parse('2026-12-27T18:05:00Z'),now=slot+2000;
const prior={schema:2,owner:'colinheinz07-spec/Wetter-App',workflow:'model-hourly.yml',runId:101,slot:slot-T,createdAt:slot-T+1000,cooldown:{DWD:null,ECMWF:null,NOAA:null},attempts:[],progress:[]};
const previous=(state=prior)=>({bytes:JSON.stringify(state),trustedRunId:state.runId});
assert.equal(readProgressArtifact({...previous(),slot,now}).state,'state_verified');
assert.equal(readProgressArtifact({slot,now}).state,'state_unavailable');
assert.equal(readProgressArtifact({...previous({...prior,schema:1}),slot,now}).state,'state_invalid');
assert.equal(readProgressArtifact({...previous({...prior,createdAt:now+1}),slot,now}).state,'state_invalid');
assert.equal(readProgressArtifact({...previous(),slot:slot+25*H,now:now+25*H}).state,'state_invalid');
const plan=dryRunPlan(slot);assert.equal(plan.lanes.length,25);
assert.equal(plan.lanes.flatMap(x=>x.paths).length,30);
assert.equal(new Set([...plan.lanes.map(l=>l.product.replace(/-de$/,'')),'icon-d2-eps']).size,9);
assert.equal(plan.eps.providerCheck,'not_checked_separate_existing_EPS_selector');
assert.equal(new Set(plan.dirs.map(d=>d.url)).size,plan.dirs.length);
assert.equal(new Set(plan.groups.map(g=>g.group)).size,plan.groups.length);
assert.ok(plan.groups.length<=PROGRESS_LIMITS.maxGroups);
for(const l of plan.lanes){assert.ok(l.variants.length>0);assert.equal(Math.min(...l.variants.map(v=>v.lead)),l.sourceMinLead);assert.equal(Math.max(...l.variants.map(v=>v.lead)),l.sourceMaxLead);}
const short=plan.lanes.find(l=>l.key==='native-maps.yml/ifs-short-de');assert.equal(short.variants.length,38);
assert.ok(short.variants.some(v=>v.lead===93&&v.resolution==='0.1'));assert.ok(short.variants.some(v=>v.lead===144&&v.resolution==='0.25'));
const eug=dryRunPlan(slot-3*H).lanes.find(l=>l.key==='icon-hourly.yml/icon-eu');assert.deepEqual([...new Set(eug.variants.map(v=>v.lead))],[48]);
const optional=plan.lanes.find(l=>l.key==='ruc-live.yml/icon-d2-ruc').variants[0].dwd.optional;
assert.equal(optional.length,2);assert.equal(optional[1].run,optional[0].run-H);assert.equal(optional[1].lead,1);
const hail=plan.lanes.find(l=>l.key==='ruc-hail.yml/icon-d2-ruc').variants[0].dwd;assert.equal(hail.objects,30);
const fakeBody=(entry)=>{
 const st=new Date(entry.run).toISOString().slice(0,13).replace(/[-T]/g,'');
 if(entry.provider==='NOAA'){
  const f=['TMP:2 m above ground','DPT:2 m above ground','PRMSL:mean sea level','UGRD:10 m above ground','VGRD:10 m above ground','TCDC:entire atmosphere','APCP:surface'];
  return f.map((v,i)=>[i+1,100*i,'d='+st,v,entry.lead===0?'anl':v==='APCP:surface'?'0-'+entry.lead+' hour acc fcst':entry.lead+' hour fcst',''].join(':')).join('\n')+'\n';
 }
 const f=entry.part==='pl'?['t']:['2t','2d','msl','tcc','10u','10v','tp'];
 return f.map((param,i)=>JSON.stringify({date:st.slice(0,8),time:st.slice(8)+'00',step:String(entry.lead),type:entry.type,stream:entry.stream,levtype:entry.part==='pl'?'pl':'sfc',param,levelist:entry.part==='pl'?'850':undefined,_offset:100*i,_length:100})).join('\n')+'\n';
};
const meta=e=>{const origin=e.provider==='NOAA'?'https://noaa-gfs-bdp-pds.s3.amazonaws.com/':'https://data.ecmwf.int/forecasts/',pair=indexAndObject(e,origin),body=fakeBody(e);return {path:e.path,provider:e.provider,origin,indexUrl:pair.index,dataUrl:pair.data,indexPresent:true,dataPresent:true,indexSize:Buffer.byteLength(body),dataSize:body.trim().split('\n').length*100,indexIdentity:'index-v1-'+e.lead,dataIdentity:'data-v1-'+e.lead};};
const grp=plan.groups.find(g=>g.provider==='NOAA'),entry=grp.entries[0],items=grp.entries.map(meta);
const p=openSharedProgress({...grp,listing:{state:'complete_catalog',items},now});
assert.equal(p.state,'progress_open');assert.equal(p.reused,0);
const e=meta(entry),evidence={state:'parsed_index',entry,origin:e.origin,objectSizeConfirmed:true,transportSizeConfirmed:true,indexSize:e.indexSize,dataSize:e.dataSize,sha256:'a'.repeat(64)};
assert.equal(addCheckedMetadata(p,entry,{...evidence,dataSize:e.dataSize+1},now).state,'object_identity_mismatch');
assert.equal(addCheckedMetadata(p,entry,evidence,now).state,'metadata_recorded');assert.equal(progressHas(p,entry),true);
assert.equal(addCheckedMetadata(p,entry,evidence,now).state,'duplicate_or_unknown_entry');
const rec=finishSharedProgress(p,now);assert.equal(rec.state,'progress_serializable');
const again=(items,at=now+T,record=rec.record)=>openSharedProgress({...grp,listing:{state:'complete_catalog',items},prior:record,now:at});
assert.equal(again(items).reused,1);
assert.equal(again(items.map((x,i)=>i===1?{...x,dataIdentity:'new-unchecked'}:x)).reused,1,'unvalidated object addition/change does not discard verified stable object');
assert.equal(again(items.map((x,i)=>i===0?{...x,indexIdentity:'changed-checked'}:x)).reused,0);
assert.equal(again(items.slice(1)).reused,0);
assert.equal(again(items,now+H+1).reused,0);
assert.equal(again([...items,items[0]]).state,'invalid_catalog');
assert.equal(again(items,now+T,{...rec.record,bits:'ff'}).reused,0);
assert.equal(again(items,now+T,{...rec.record,expected:'0'.repeat(64)}).reused,0);
const noIdentity=items.map(x=>({...x,indexIdentity:null,dataIdentity:null}));
const q=openSharedProgress({...grp,listing:{state:'complete_catalog',items:noIdentity},now});
assert.equal(addCheckedMetadata(q,entry,evidence,now).state,'metadata_recorded');
assert.equal(finishSharedProgress(q,now).state,'unstable_listing_identity');
const lane=plan.lanes.find(l=>l.key==='native-maps.yml/ifs-de');
const reserve={lane:lane.key,run:lane.candidateRun,resolution:'0.1',lead:360,inventoryDigest:'a'.repeat(64),stage:'post_ambiguous',attemptedAt:slot-T+1000,runId:null,retryNotBefore:null};
const priorHold={...prior,cooldown:{...prior.cooldown,ECMWF:now+2*H},attempts:[reserve]};
const hold=readProgressArtifact({...previous(priorHold),slot,now});
const output=makeProgressArtifact({prior:hold,runId:102,slot,now,cooldown:{ECMWF:now+H},progress:[rec.record]});
assert.equal(output.state,'state_serialized');
const restored=readProgressArtifact({bytes:output.bytes,trustedRunId:102,slot:slot+T,now:now+T});
assert.deepEqual(restored.stateData.attempts,[reserve]);assert.equal(restored.stateData.cooldown.ECMWF,now+2*H);
assert.equal(restored.stateData.progress.length,1);
assert.equal(readProgressArtifact({...previous({...prior,attempts:[reserve,reserve]}),slot,now}).state,'state_invalid');
assert.equal(makeProgressArtifact({prior:hold,runId:102,slot,now,progress:[rec.record,rec.record]}).state,'state_invalid');
assert.equal(makeProgressArtifact({prior:hold,runId:102,slot,now,progress:Array(13).fill(rec.record)}).state,'state_invalid');
// Fill with unique reservations until adding valid progress records would
// exceed the true 16 KiB artifact byte limit; never trim an unresolved row.
let attempts=[];
for(let i=0;i<64;i++){
 const a={...reserve,lane:plan.lanes[i%25].key,lead:i,inventoryDigest:'b'.repeat(64)};
 const v={...prior,attempts:[...attempts,a]};if(Buffer.byteLength(JSON.stringify(v))>PROGRESS_LIMITS.maxBytes-100)break;attempts.push(a);
}
const capped=readProgressArtifact({...previous({...prior,attempts}),slot,now});
assert.equal(capped.state,'state_verified');
const records=Array.from({length:12},(_,i)=>({...rec.record,group:'cap/'+i}));
assert.equal(makeProgressArtifact({prior:capped,runId:102,slot,now,progress:records}).state,'state_capacity_exceeded');
assert.equal(capped.stateData.attempts.length,attempts.length);

function htmlDirectory(d){
 const path=decodeURIComponent(new URL(d.url).pathname),rows=Array.from({length:121},(_,i)=>{const n='PT'+String(i).padStart(3,'0')+'H00M.grib2';return '<a href="'+n+'">'+n+'</a>  27-Dec-2026 18:00:00  1234';}).join('\r\n');
 return '<html>\r\n<head><title>Index of '+path+'</title></head>\r\n<body>\r\n<h1>Index of '+path+'</h1><hr><pre><a href="../">../</a>\r\n'+rows+'\r\n</pre><hr></body>\r\n</html>\r\n';
}
let time=now,calls=[];
function fixture(options={}){
 return {
  async directory(d){calls.push('DWD:'+d.url);time+=10;return options.blockDWD?{status:429,retryAfterUntil:time+2*H}:{status:200,finalUrl:d.url,body:htmlDirectory(d)};},
  async catalog(g){calls.push(g.group);time+=10;if(options.blockECMWF&&g.provider==='ECMWF')return {status:403};return {status:200,complete:!options.truncated,items:g.entries.slice(0,options.partial?1:undefined).map(meta)};},
  async index(e,x){calls.push('index:'+e.path);time+=10;return {status:200,finalUrl:x.indexUrl,body:fakeBody(e)};}
 };
}
const run=async(opts={})=>{time=now;calls=[];return dryRunMetadata({slot,runId:102,priorArtifact:previous(),clock:()=>time,transport:fixture(opts),...opts});};
const d=await run();assert.equal(d.state,'dry_run_metadata_only');assert.equal(d.dispatch,false);assert.equal(d.requests,60);assert.equal(d.stopped,'request_cap');
assert.equal(d.logs.length,d.requests);assert.equal(new Set(calls).size,calls.length);
assert.ok(d.logs.every(x=>x.finishedAt>=x.startedAt));
assert.equal(d.lanes.length,25);assert.equal(d.eps.providerCheck,'not_checked_separate_existing_EPS_selector');
assert.ok(d.lanes.filter(l=>l.provider==='DWD').every(l=>l.variants.some(v=>v.state==='complete_metadata_inventory')));
assert.ok(d.lanes.filter(l=>l.provider!=='DWD').some(l=>l.variants.some(v=>v.state==='pending_metadata_inventory')));
const next=readProgressArtifact({bytes:d.progressArtifact,trustedRunId:102,slot:slot+T,now:now+T});assert.equal(next.state,'state_verified');assert.ok(next.stateData.progress.length>0);
const seenIndex=new Set(d.logs.filter(x=>x.kind==='index'&&x.status===200).map(x=>x.key));
time=now+T;calls=[];
const subsequent=await dryRunMetadata({slot:slot+T,runId:103,priorArtifact:{bytes:d.progressArtifact,trustedRunId:102},clock:()=>time,transport:fixture()});
assert.equal(subsequent.state,'dry_run_metadata_only');assert.ok(subsequent.logs.filter(x=>x.kind==='index').every(x=>!seenIndex.has(x.key)),'stable verified index proof reused across slots');
assert.ok(subsequent.logs.some(x=>x.kind==='catalog'));assert.ok(subsequent.logs.some(x=>x.kind==='directory'));
const blocked=await run({blockDWD:true,blockECMWF:true});assert.equal(blocked.logs.filter(x=>x.provider==='DWD').length,1);assert.equal(blocked.logs.filter(x=>x.provider==='ECMWF').length,1);
assert.equal(blocked.lanes.filter(l=>l.provider==='DWD'&&l.firstCheckStartedAt!==null).length,plan.lanes.filter(l=>l.provider==='DWD'&&l.variants.some(v=>v.dwd.dirs.some(d=>d.url===plan.dirs[0].url))).length); // exactly shared first field
const back=readProgressArtifact({bytes:blocked.progressArtifact,trustedRunId:102,slot:slot+T,now:now+T});assert.ok(back.stateData.cooldown.DWD>now+H);
assert.ok(blocked.logs.some(x=>x.provider==='NOAA'));
time=now+T;calls=[];
const cooled=await dryRunMetadata({slot:slot+T,runId:103,priorArtifact:{bytes:blocked.progressArtifact,trustedRunId:102},clock:()=>time,transport:fixture()});
assert.ok(cooled.logs.every(x=>x.provider==='NOAA'));assert.ok(cooled.lanes.filter(l=>l.provider!=='NOAA').every(l=>l.firstCheckStartedAt===null&&l.lastCheckFinishedAt===null&&l.providerBlocked));
const absent=await run({partial:true});assert.equal(absent.logs.filter(x=>x.kind==='index').length,0);
const malformed=await run({truncated:true});assert.equal(malformed.logs.filter(x=>x.kind==='index').length,0);
const cappedRun=await run({maxCalls:1});assert.equal(cappedRun.requests,1);
assert.ok(cappedRun.lanes.some(l=>l.firstCheckStartedAt===null));
const expired=await run({maxWall:1});assert.equal(expired.requests,1);assert.equal(expired.stopped,'deadline');
const fullState=await run({priorArtifact:previous({...prior,attempts})});assert.equal(fullState.state,'state_capacity_exceeded');assert.equal(fullState.progressArtifact,null);assert.ok(fullState.requests<60);assert.equal(capped.stateData.attempts.length,attempts.length);
const noPrior=await run({priorArtifact:null});assert.equal(noPrior.requests,0);assert.equal(noPrior.state,'state_unavailable');
console.log('PASS pure shared ledger (actual 16KiB byte cap), all 25 lanes, deduped metadata, catalog identity/reset, expiry, provider stop and bounded dry run; no source or dispatch');
