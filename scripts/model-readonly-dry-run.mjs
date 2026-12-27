// Explicit one-shot, read-only dry-run CLI for the existing verify job.
// Never imported by coordinate/main. No token, no POST, no artifact writes.
import {readFileSync} from 'node:fs';
import {pathToFileURL} from 'node:url';
import {groups,nativeGroups,checkManifest,expected} from './model-hourly.mjs';
import {dryRunMetadata} from './source-dry-run.mjs';
import {boundedMetadataBody,createOfficialMetadataTransport} from './source-http-metadata.mjs';
const DATA='colinheinz07-spec/Wetter-App',MOBILE='colinheinz07-spec/Wetter-App-Mobile';
const BRANCH='refs/heads/dot/source-control-inventory-state-contract-20261227',WF=DATA+'/.github/workflows/model-hourly.yml@'+BRANCH;
const ROOT='https://raw.githubusercontent.com/',TICK=300000,HOUR=3600000,MAX_MANIFEST=31,MAX_MANIFEST_WALL=30000,MAX_OVERALL=120000;
const allowed=/^(main\/data\/[a-z0-9-]+\.meta\.json|generated-[a-z0-9-]+\/(?:point-index\.json|index\.json))$/;
const hash=/^[a-f0-9]{64}$/;
export function validateDryRunContext(env,event,now){
 const slot=Date.parse(env.MODEL_SLOT_UTC),runId=Number(env.GITHUB_RUN_ID);
 if(env.GITHUB_REPOSITORY!==DATA||env.GITHUB_EVENT_NAME!=='workflow_dispatch'||env.GITHUB_REF!==BRANCH||env.GITHUB_WORKFLOW_REF!==WF||env.GITHUB_RUN_ATTEMPT!=='1'||env.MODEL_MODE!=='dry_run'||event?.inputs?.mode!=='dry_run'||event.inputs.slot_utc!==env.MODEL_SLOT_UTC||!Number.isSafeInteger(runId)||runId<=0||!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:00(?:\.000)?Z$/.test(env.MODEL_SLOT_UTC)||!Number.isSafeInteger(slot)||slot%TICK||!Number.isSafeInteger(now)||now<slot||now-slot>=TICK)return {state:'invalid_or_expired_explicit_dry_run'};
 return {state:'verified_readonly_event',slot,runId,queueDelayMs:now-slot};
}
export function epsManifestStatus({slot,status,body,size}){
 const latest=Math.floor(slot/(3*HOUR))*3*HOUR;
 if(status===404)return {state:'manifest_missing',latest,provider:'not_checked'};
 if(status!==200)return {state:'manifest_unknown',latest,provider:'not_checked'};
 if(!Number.isSafeInteger(size)||size<=0||size>4096)return {state:'manifest_invalid',latest,provider:'not_checked'};
 let v;try{v=JSON.parse(body)}catch{return {state:'manifest_invalid',latest,provider:'not_checked'}}
 const run=Date.parse(v?.run),invalid=()=>({state:'manifest_invalid',latest,provider:'not_checked'});
 // Same compact schema as Mobile scripts/eps-publication-metadata.py;
 // never claim the provider's 42 objects or compressed weather packet checked.
 if(v?.schema!==1||v.model!=='ICON-D2-EPS'||v.quantity!=='T_2M'||v.product!=='uncalibrated-member-frequencies'||!Number.isSafeInteger(run)||run%(3*HOUR)||run>latest||typeof v.run!=='string'||!/(Z|\+00:00)$/.test(v.run)||!Array.isArray(v.members)||v.members.length!==20||v.members.some((m,i)=>m!==i+1)||!Array.isArray(v.frames)||v.frames.length!==2)return invalid();
 for(let i=0;i<2;i++){const f=v.frames[i],lead=[6,12][i];if(f?.lead!==lead||Date.parse(f.valid)!==run+lead*HOUR||!Array.isArray(f.memberSha256)||f.memberSha256.length!==20||new Set(f.memberSha256).size!==20||f.memberSha256.some(h=>typeof h!=='string'||!hash.test(h))||!Number.isSafeInteger(f.validCells)||f.validCells<1||f.validCells>551*451)return invalid();}
 if(v.packet?.path!=='temperature.json.gz'||!Number.isSafeInteger(v.packet.size)||v.packet.size<1||v.packet.size>220000||!hash.test(v.packet.sha256||''))return invalid();
 return {state:run===latest?'cadence_manifest_current':'cadence_manifest_behind',run,latest,provider:'not_checked',packetDownloaded:false,existingEPSSelectorMustCheck42:true};
}
export async function readManifestSummary({slot,fetcher=fetch,clock=()=>Date.now(),maxCalls=MAX_MANIFEST,maxWall=MAX_MANIFEST_WALL}={}){
 const start=clock(),deadline=Math.min(start+maxWall,slot+TICK-1),logs=[],rows=[];
 if(!Number.isSafeInteger(slot)||slot%TICK||start<slot||start-slot>=TICK||!Number.isInteger(maxCalls)||maxCalls<1||maxCalls>MAX_MANIFEST||!Number.isInteger(maxWall)||maxWall<1||maxWall>MAX_MANIFEST_WALL)return {state:'invalid_manifest_probe',requests:0,rows:[],eps:{state:'not_checked',provider:'not_checked'}};
 let requests=0,stopped=null;
 const products=[...groups.flatMap(g=>g.products),...nativeGroups];
 async function get(repo,path,cap){
  const before=clock();
  if(stopped||requests>=maxCalls||before>=deadline){stopped=stopped??(requests>=maxCalls?'manifest_call_cap':'manifest_deadline');return {status:0,skipped:stopped};}
  if(!(repo===DATA&&allowed.test(path)||repo===MOBILE&&path==='mobile-eps-data/index.json'))return {status:0,error:'manifest_path_refused'};
  const url=ROOT+repo+'/'+path+'?dryrun='+slot;requests++;
  let out;
  try{
   const r=await fetcher(url,{method:'GET',redirect:'manual',cache:'no-store',credentials:'omit',signal:AbortSignal.timeout(Math.max(1,Math.min(5000,deadline-before))),headers:{Accept:'application/json','Accept-Encoding':'identity','User-Agent':'WetterNah-readonly-manifest/1.0'}});
   if(r.url!==url||r.redirected||r.status>=300&&r.status<400){stopped='manifest_redirect_refused';out={status:0,error:stopped};}
   else if([401,403,429].includes(r.status)||r.status>=500){stopped='manifest_provider_blocked';out={status:r.status,error:stopped};}
   else if(r.status!==200)out={status:r.status};
   else if(r.headers.get('content-encoding')&&!/^identity$/i.test(r.headers.get('content-encoding')))out={status:0,error:'encoded_body_refused'};
   else {const b=await boundedMetadataBody(r,cap);out={status:200,body:b.body,size:b.bytes};}
  }catch{out={status:0,error:'manifest_transport_unknown'};}
  const finish=clock();if(finish>=deadline){stopped='manifest_deadline';out={status:0,error:stopped};}
  logs.push({repo,path,startedAt:before,finishedAt:finish,status:out.status,error:out.error??null,bytes:out.size??null});
  return out;
 }
 for(const p of products){
  const r=await get(DATA,p.path,512*1024);let row={product:p.id,path:p.path,sourceCandidateRun:expected({...p,lag:0},slot),manifestCheck:r.skipped?'not_checked':r.status===404?'missing':'unknown'};
  if(r.status===200)try{
   const d=JSON.parse(r.body),existing=checkManifest(p,d,slot,clock()),latest=checkManifest({...p,lag:0},d,slot,clock());
   row={...row,manifestCheck:existing.state,latestCandidateComparison:latest.state,run:existing.run??null,generated:existing.generated??null,resolution:Number.isFinite(d?.grid?.step)?d.grid.step:null,declaredLead:Number.isInteger(d?.maxHour)?d.maxHour:Array.isArray(d?.hours)&&d.hours.length&&d.hours.every(Number.isInteger)?d.hours.at(-1):null};
  }catch{row.manifestCheck='invalid';}
  rows.push(row);
 }
 const e=await get(MOBILE,'mobile-eps-data/index.json',4096),eps=e.skipped?{state:'not_checked',reason:e.skipped,provider:'not_checked'}:epsManifestStatus({slot,status:e.status,body:e.body,size:e.size});
 return {state:'manifest_metadata_only',requests,startedAt:start,finishedAt:clock(),stopped,rows,eps,logs};
}
export async function runReadOnlyDryRun({env,event,clock=()=>Date.now(),fetcher=fetch}={}){
 const started=clock(),ctx=validateDryRunContext(env,event,started);
 if(ctx.state!=='verified_readonly_event')return {...ctx,dispatch:false,sourceRequests:0,manifestRequests:0};
 const {slot,runId}=ctx,overall=Math.min(started+MAX_OVERALL,slot+TICK-1);
 const manifest=await readManifestSummary({slot,fetcher,clock,maxWall:Math.min(MAX_MANIFEST_WALL,Math.max(1,overall-clock()))});
 const sourceStart=clock(),remaining=Math.min(90000,overall-sourceStart);
 if(remaining<=0)return {state:'dry_run_deadline_before_source',dispatch:false,manifest,manifestRequests:manifest.requests,sourceRequests:0,queueDelayMs:ctx.queueDelayMs};
 const transport=createOfficialMetadataTransport({fetcher,clock,started:sourceStart,maxWall:remaining,maxCalls:60});
 const source=await dryRunMetadata({slot,runId,clock,transport,maxWall:remaining,maxCalls:60,readOnlyBootstrap:true});
 const ledger=transport.ledger();
 return {state:source.state==='dry_run_metadata_only'?'read_only_metadata_measurement':'dry_run_source_unavailable',slot,runId,queueDelayMs:ctx.queueDelayMs,startedAt:started,finishedAt:clock(),manifestRequests:manifest.requests,sourceRequests:ledger.requests,totalRequests:manifest.requests+ledger.requests,manifest,source,sourceHTTP:ledger,dispatch:false,artifactPublished:false,reservationAuthority:false};
}
async function main(){
 const env=process.env,event=JSON.parse(readFileSync(env.GITHUB_EVENT_PATH,'utf8'));
 const r=await runReadOnlyDryRun({env,event});
 if(r.dispatch!==false||r.artifactPublished===true||r.reservationAuthority===true||r.source?.progressArtifact!=null||r.totalRequests>91)throw Error('unsafe dry-run result');
 console.log('model-dry-run-summary '+JSON.stringify({state:r.state,slot:r.slot,runId:r.runId,queueDelayMs:r.queueDelayMs,startedAt:r.startedAt,finishedAt:r.finishedAt,sourceHTTP:r.sourceRequests,manifestHTTP:r.manifestRequests,totalHTTP:r.totalRequests,sourceState:r.source?.state,sourceStopped:r.source?.stopped,httpStopped:r.sourceHTTP?.stopped,manifestStopped:r.manifest?.stopped,ephemeral:r.source?.stateMode,dispatch:false,artifactPublished:false,reservationAuthority:false}));
 for(const row of r.manifest?.rows||[])console.log('model-dry-run-manifest '+JSON.stringify(row));
 console.log('model-dry-run-eps '+JSON.stringify(r.manifest?.eps??{state:'not_checked',provider:'not_checked'}));
 for(const lane of r.source?.lanes||[]){
  const resolutions=[...new Set(lane.variants.map(v=>v.resolution))],coverage=resolutions.map(res=>{
   const vs=lane.variants.filter(v=>v.resolution===res),complete=vs.filter(v=>v.state==='complete_metadata_inventory');
   return {resolution:res,highestMetadataCompleteLead:complete.length?Math.max(...complete.map(v=>v.lead)):null,maxRequestedLead:Math.max(...vs.map(v=>v.lead)),maxLeadStatus:vs.at(-1).state,maxLeadPresent:vs.at(-1).present??null,maxLeadObjects:vs.at(-1).objects??null,optional:vs.at(-1).optional??null};
  });
  console.log('model-dry-run-source '+JSON.stringify({...lane,variants:undefined,coverage,metadataOnly:true}));
 }
 for(const x of r.source?.logs||[])console.log('model-dry-run-logical '+JSON.stringify(x));
 for(const x of r.sourceHTTP?.logs||[])console.log('model-dry-run-http '+JSON.stringify(x));
 for(const x of r.manifest?.logs||[])console.log('model-dry-run-manifest-http '+JSON.stringify(x));
 if(r.state!=='read_only_metadata_measurement')process.exitCode=1;
}
if(process.argv[1]&&pathToFileURL(process.argv[1]).href===import.meta.url)await main();
