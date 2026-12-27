import assert from 'node:assert/strict';
import {auditContext,makeAuditCheckpoint,auditArtifactName,AUDIT_LIMIT} from './source-audit-checkpoint.mjs';
import {readControlArtifact} from './model-source-control-contract.mjs';
import {dryRunPlan,dryRunMetadata,epsAuditExpected} from './source-dry-run.mjs';
import {officialMetadataURL} from './source-http-metadata.mjs';
import {parseDwdDirectory} from './dwd-source-metadata.mjs';
import {validateAuditEvent,runSourceAudit} from './model-source-audit.mjs';
const T=300000,H=3600000,slot=Date.parse('2026-12-27T19:05:00Z'),now=slot+1000,head='a'.repeat(40);
const data='colinheinz07-spec/Wetter-App',branch='refs/heads/dot/source-control-inventory-state-contract-20261227';
const env=(s,seq,run,prior='')=>({GITHUB_REPOSITORY:data,GITHUB_EVENT_NAME:'workflow_dispatch',GITHUB_REF:branch,GITHUB_WORKFLOW_REF:data+'/.github/workflows/model-hourly.yml@'+branch,GITHUB_RUN_ATTEMPT:'1',GITHUB_RUN_ID:String(run),GITHUB_SHA:head,MODEL_MODE:'source_audit',MODEL_SLOT_UTC:new Date(s).toISOString(),AUDIT_SEQUENCE:String(seq),AUDIT_PRIOR_RUN_ID:String(prior)});
const event=e=>({inputs:{mode:'source_audit',slot_utc:e.MODEL_SLOT_UTC,audit_sequence:e.AUDIT_SEQUENCE,audit_prior_run_id:e.AUDIT_PRIOR_RUN_ID}});
const e1=env(slot,1,101),ev1=event(e1),ctx=validateAuditEvent(e1,ev1,now,null);
assert.equal(ctx.state,'audit_bootstrap');assert.equal(ctx.reservationAuthority,false);
assert.equal(validateAuditEvent({...e1,GITHUB_REF:'refs/heads/main'},ev1,now,null).state,'invalid_explicit_audit_event');
assert.equal(validateAuditEvent(e1,ev1,now+T,null).state,'invalid_or_expired_audit');
assert.equal(auditContext({slot:slot-T,now:now-T,runId:101,head,sequence:1}).state,'invalid_or_expired_audit');
assert.equal(auditContext({slot,now,runId:101,head,sequence:1,priorRunId:99}).state,'invalid_bootstrap');
assert.equal(auditArtifactName(1,101),'wetternah-source-audit-v1-1-101');
const cp=makeAuditCheckpoint(ctx,{now,cooldown:{DWD:now+H},progress:[]});
assert.equal(cp.state,'audit_checkpoint_serialized');assert.ok(cp.byteLength<=AUDIT_LIMIT);
assert.equal(makeAuditCheckpoint({...ctx,head:'bad'},{now,progress:[]}).state,'audit_checkpoint_invalid');assert.equal(makeAuditCheckpoint({...ctx,reservationAuthority:true},{now,progress:[]}).state,'audit_checkpoint_invalid');
assert.equal(readControlArtifact({bytes:cp.bytes,trustedRunId:101,slot:slot+T,now:now+T}).state,'state_invalid','audit cannot become production control state');
const envelope=(body=cp.bytes,verifiedAt=now+T)=>({scope:'verified_audit_transport_only',priorRunId:101,artifactId:7,archiveDigest:'b'.repeat(64),verifiedAt,body});
const e2=env(slot+T,2,102,101),ev2=event(e2);
assert.equal(validateAuditEvent(e2,ev2,now+T,null).state,'audit_prior_unavailable');
const ctx2=validateAuditEvent(e2,ev2,now+T,envelope());
assert.equal(ctx2.state,'audit_prior_verified_read_only');assert.equal(ctx2.cooldown.DWD,now+H);
for(const patch of [{head:'c'.repeat(40)},{slot:slot-T},{sequence:3},{reservationAuthority:true},{schema:2},{createdAt:slot+T},{runId:999}]){
 const b=JSON.stringify({...JSON.parse(cp.bytes),...patch});
 assert.equal(validateAuditEvent(e2,ev2,now+T,envelope(b)).state,'audit_prior_invalid');
}
assert.equal(validateAuditEvent(e2,ev2,now+T,{...envelope(),archiveDigest:'bad'}).state,'audit_prior_unavailable');
assert.equal(validateAuditEvent(e2,ev2,now+T,envelope(cp.bytes,now+2*T)).state,'audit_prior_unavailable');
assert.equal(validateAuditEvent(env(slot+2*T,2,102,101),event(env(slot+2*T,2,102,101)),now+2*T,envelope(cp.bytes,now+2*T)).state,'invalid_or_expired_audit');
assert.equal(auditContext({slot:slot+T,now:now+T,runId:101,head,sequence:1}).state,'invalid_or_expired_audit');
assert.equal(auditContext({slot:slot+9*T,now:now+9*T,runId:101,head,sequence:1}).state,'invalid_or_expired_audit');
assert.equal(makeAuditCheckpoint(ctx2,{now:now+T,cooldown:{DWD:now+T},progress:[]}).state,'audit_checkpoint_serialized');
const p=dryRunPlan(slot,{includeEPS:true}),base=dryRunPlan(slot),eps=epsAuditExpected(p.eps.candidateRun);
assert.equal(base.dirs.length,30);assert.equal(p.dirs.length,50);assert.equal(p.groups.length,7);assert.equal(p.lanes.length,25);
assert.equal(eps.length,22);assert.equal(eps.reduce((n,x)=>n+x.leads.length,0),42);assert.equal(new Set(p.dirs.map(d=>d.url)).size,50);
assert.ok(eps.every(d=>officialMetadataURL('DWD',d.url,'GET')));
assert.equal(officialMetadataURL('DWD',eps[2].url.replace('/e/01/','/e/00/'),'GET'),false);
assert.equal(officialMetadataURL('DWD',eps[2].url.replace('/e/01/','/e/21/'),'GET'),false);
assert.equal(officialMetadataURL('DWD',eps[2].url.replace('/p/T_2M/','/p/CLCT/'),'GET'),false);
assert.equal(officialMetadataURL('DWD',eps[2].url+'PT006H00M.grib2','GET'),false);
function dir(url,leads){
 const path=decodeURIComponent(new URL(url).pathname),rows=leads.map(i=>{const n='PT'+String(i).padStart(3,'0')+'H00M.grib2';return '<a href="'+n+'">'+n+'</a>  27-Dec-2026 18:00:00  1234';}).join('\r\n');
 return '<html>\r\n<head><title>Index of '+path+'</title></head>\r\n<body>\r\n<h1>Index of '+path+'</h1><hr><pre><a href="../">../</a>\r\n'+rows+'\r\n</pre><hr></body>\r\n</html>\r\n';
}
assert.equal(parseDwdDirectory({requestedUrl:eps[2].url,finalUrl:eps[2].url,body:dir(eps[2].url,[6,12])}).state,'parsed_directory');
assert.equal(parseDwdDirectory({requestedUrl:eps[2].url,finalUrl:eps[2].url,body:dir(eps[3].url,[6,12])}).state,'invalid_identity');
let time=now,calls=[];
const gPlan=p.groups.find(g=>g.provider==='NOAA'),gPrefix=gPlan.entries[0].path.replace(/\d{3}$/,'');
const gBody=e=>{const t=new Date(e.run).toISOString().slice(0,13).replace(/[-T]/g,''),f=['TMP:2 m above ground','DPT:2 m above ground','PRMSL:mean sea level','UGRD:10 m above ground','VGRD:10 m above ground','TCDC:entire atmosphere','APCP:surface'];return f.map((v,i)=>[i+1,100*i,'d='+t,v,e.lead===0?'anl':v==='APCP:surface'?'0-'+e.lead+' hour acc fcst':e.lead+' hour fcst',''].join(':')).join('\n')+'\n';};
const gCatalog=(change=false)=>{const items=gPlan.entries.flatMap((e,i)=>[[e.path+'.idx',Buffer.byteLength(gBody(e)),(change&&i===0?'changed-':'idx-')+e.lead],[e.path,700,'data-'+e.lead]]).map(([key,size,tag])=>'<Contents><Key>'+key+'</Key><LastModified>2026-12-27T18:00:00Z</LastModified><ETag>&quot;'+tag+'&quot;</ETag><Size>'+size+'</Size></Contents>');return '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><Name>noaa-gfs-bdp-pds</Name><Prefix>'+gPrefix+'</Prefix><KeyCount>'+items.length+'</KeyCount><IsTruncated>false</IsTruncated>'+items.join('')+'</ListBucketResult>';};
function mockFetch({missingMember=false,malformedMember=false,blockDWD=false,readyNOAA=false,changeNOAA=false}={}){
 return async(u,o)=>{
  assert.ok(['GET','HEAD'].includes(o.method));assert.equal(o.redirect,'manual');assert.equal(o.credentials,'omit');assert.ok(!Object.keys(o.headers).some(k=>k.toLowerCase()==='authorization'));
  calls.push(u);time+=10;
  let status=404,body='',headers={};
  if(u.startsWith('https://opendata.dwd.de/')){
   if(blockDWD){status=429;headers['Retry-After']='3600';}
   else if(u.includes('/icon-d2-eps/')){
    status=200;
    body=malformedMember&&u.includes('/e/03/')?'bad':dir(u,missingMember&&u.includes('/e/02/')?[6]:[6,12]);
   }else if(u.includes('/p/CLON/')||u.includes('/p/CLAT/')){status=200;body=dir(u,[0]);}
  }else if(readyNOAA&&u.startsWith('https://noaa-gfs-bdp-pds.s3.amazonaws.com/')){
   if(u.includes('?list-type=2')){status=200;body=gCatalog(changeNOAA);}
   else{const e=gPlan.entries.find(x=>u.endsWith(x.path+'.idx'));if(e){status=200;body=gBody(e);headers.ETag='"'+(changeNOAA&&e.lead===0?'changed-':'idx-')+e.lead+'"';}}
  }
  const r=new Response(body,{status,headers:{...headers,'Content-Length':String(Buffer.byteLength(body))}});Object.defineProperty(r,'url',{value:u});return r;
 };
}
const a=await runSourceAudit({env:e1,event:ev1,clock:()=>time,fetcher:mockFetch()});
assert.equal(a.state,'audit_metadata_measurement');assert.equal(a.dispatch,false);assert.equal(a.reservationAuthority,false);assert.equal(a.source.progressArtifact,null);
assert.equal(a.sourceRequests,57);assert.equal(a.manifestRequests,31);assert.equal(a.totalRequests,88);
assert.equal(a.source.eps.providerCheck,'complete_metadata_inventory');assert.equal(a.source.eps.namedObjectsPresent,42);assert.equal(a.manifest.eps.provider,'not_checked');assert.equal(a.manifest.eps.state,'manifest_missing');assert.equal(a.source.eps.existingEPSSelectorStillAuthoritative,true);
assert.ok(a.source.auditCheckpoint);assert.equal(JSON.parse(a.source.auditCheckpoint).reservationAuthority,false);
assert.equal(new Set(calls).size,calls.length);
time=now;calls=[];
const b=await runSourceAudit({env:e1,event:ev1,clock:()=>time,fetcher:mockFetch({missingMember:true,malformedMember:true})});
assert.equal(b.source.eps.providerCheck,'provider_metadata_unknown_or_partial');assert.equal(b.source.eps.namedObjectsPresent,39);assert.equal(b.source.eps.pendingObjects,1);assert.equal(b.source.eps.unknownObjects,2);
time=now;calls=[];
const c=await runSourceAudit({env:e1,event:ev1,clock:()=>time,fetcher:mockFetch({blockDWD:true})});
assert.equal(c.sourceHTTP,undefined); // exact HTTP ledger available under http
assert.equal(c.http.logs.filter(x=>x.provider==='DWD').length,1);assert.equal(c.source.eps.unknownObjects,42);
time=now+T;calls=[];
const d=await runSourceAudit({env:e2,event:ev2,priorEnvelope:envelope(c.source.auditCheckpoint,time),clock:()=>time,fetcher:mockFetch()});
assert.equal(d.state,'audit_metadata_measurement');assert.equal(d.http.logs.filter(x=>x.provider==='DWD').length,0);assert.equal(d.source.eps.unknownObjects,42);assert.equal(d.source.eps.firstCheckStartedAt,null);
assert.equal(JSON.parse(d.source.auditCheckpoint).cooldown.DWD,JSON.parse(c.source.auditCheckpoint).cooldown.DWD);
time=now+T;calls=[];
const fail=await runSourceAudit({env:e2,event:ev2,priorEnvelope:null,clock:()=>time,fetcher:mockFetch()});assert.equal(fail.state,'audit_prior_unavailable');assert.equal(calls.length,0);
const e3=env(slot+2*T,3,103,102),e3ev=event(e3);
const prev={scope:'verified_audit_transport_only',priorRunId:102,artifactId:8,archiveDigest:'c'.repeat(64),verifiedAt:now+2*T,body:d.source.auditCheckpoint};
assert.equal(validateAuditEvent(e3,e3ev,now+2*T,prev).state,'audit_prior_verified_read_only');
assert.equal(validateAuditEvent(e3,e3ev,now+3*T,prev).state,'invalid_or_expired_audit');

// Actual transport adapter uses one mock S3 complete catalog, only three
// exact index GETs fit the source HTTP budget; continuation rechecks listing
// identity and never reuses a changed object proof.
time=now;calls=[];
const firstProgress=await runSourceAudit({env:e1,event:ev1,clock:()=>time,fetcher:mockFetch({readyNOAA:true})});
assert.equal(firstProgress.sourceRequests,60);assert.equal(firstProgress.totalRequests,91);
const firstIndexes=firstProgress.http.logs.filter(x=>x.url.endsWith('.idx')).map(x=>x.url);
assert.equal(firstIndexes.length,3);assert.equal(JSON.parse(firstProgress.source.auditCheckpoint).progress.length,1);
time=now+T;calls=[];
const cont=await runSourceAudit({env:e2,event:ev2,priorEnvelope:envelope(firstProgress.source.auditCheckpoint,time),clock:()=>time,fetcher:mockFetch({readyNOAA:true})});
const nextIndexes=cont.http.logs.filter(x=>x.url.endsWith('.idx')).map(x=>x.url);assert.equal(nextIndexes.length,3);assert.ok(nextIndexes.every(x=>!firstIndexes.includes(x)));
assert.equal(cont.sourceRequests,60);assert.notEqual(JSON.parse(firstProgress.source.auditCheckpoint).progress[0].bits,JSON.parse(cont.source.auditCheckpoint).progress[0].bits);
time=now+T;calls=[];
const changed=await runSourceAudit({env:e2,event:ev2,priorEnvelope:envelope(firstProgress.source.auditCheckpoint,time),clock:()=>time,fetcher:mockFetch({readyNOAA:true,changeNOAA:true})});
const changedIndexes=changed.http.logs.filter(x=>x.url.endsWith('.idx')).map(x=>x.url);assert.equal(changedIndexes[0],firstIndexes[0]);assert.equal(changed.sourceRequests,60);

console.log('PASS audit-only checkpoint scope/sequence/expiry/digest identity, no production authority; 42 separate EPS metadata objects and 3-slot no-false-current guards; mocked only');
