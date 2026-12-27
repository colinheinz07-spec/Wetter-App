// Existing workflow explicit draft-only audit continuation. The checkpoint
// carries only metadata progress and provider cooldown, never control state.
import {readFileSync,writeFileSync,existsSync} from 'node:fs';
import {join} from 'node:path';
import {pathToFileURL} from 'node:url';
import {auditContext,AUDIT_LIMIT} from './source-audit-checkpoint.mjs';
import {readManifestSummary} from './model-readonly-dry-run.mjs';
import {createOfficialMetadataTransport} from './source-http-metadata.mjs';
import {dryRunMetadata} from './source-dry-run.mjs';
const DATA='colinheinz07-spec/Wetter-App',BRANCH='refs/heads/dot/source-control-inventory-state-contract-20261227',WF=DATA+'/.github/workflows/model-hourly.yml@'+BRANCH,T=300000;
export function validateAuditEvent(env,event,now,priorEnvelope){
 if(env.GITHUB_REPOSITORY!==DATA||env.GITHUB_EVENT_NAME!=='workflow_dispatch'||env.GITHUB_REF!==BRANCH||env.GITHUB_WORKFLOW_REF!==WF||env.GITHUB_RUN_ATTEMPT!=='1'||env.MODEL_MODE!=='source_audit'||event?.inputs?.mode!=='source_audit'||event.inputs.slot_utc!==env.MODEL_SLOT_UTC||String(event.inputs.audit_sequence)!==env.AUDIT_SEQUENCE||String(event.inputs.audit_prior_run_id??'')!==env.AUDIT_PRIOR_RUN_ID||!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:00\.000Z$/.test(env.MODEL_SLOT_UTC||'')||!['1','2','3'].includes(env.AUDIT_SEQUENCE)||typeof env.AUDIT_PRIOR_RUN_ID!=='string'||env.AUDIT_PRIOR_RUN_ID!==''&&!/^[1-9]\d{0,15}$/.test(env.AUDIT_PRIOR_RUN_ID))return {state:'invalid_explicit_audit_event'};
 return auditContext({slot:Date.parse(env.MODEL_SLOT_UTC),now,runId:Number(env.GITHUB_RUN_ID),head:env.GITHUB_SHA,sequence:Number(env.AUDIT_SEQUENCE),priorRunId:env.AUDIT_PRIOR_RUN_ID===''?null:Number(env.AUDIT_PRIOR_RUN_ID),priorEnvelope});
}
export async function runSourceAudit({env,event,priorEnvelope,clock=()=>Date.now(),fetcher=fetch}={}){
 const started=clock(),ctx=validateAuditEvent(env,event,started,priorEnvelope);
 if(!['audit_bootstrap','audit_prior_verified_read_only'].includes(ctx.state))return {...ctx,dispatch:false,reservationAuthority:false,sourceRequests:0,manifestRequests:0};
 const {slot,runId,sequence}=ctx,overall=Math.min(started+120000,slot+T-1);
 const manifest=await readManifestSummary({slot,fetcher,clock,maxWall:Math.min(30000,Math.max(1,overall-clock()))});
 const start=clock(),remaining=Math.min(90000,overall-start);
 if(remaining<=0)return {state:'audit_deadline_before_source',dispatch:false,reservationAuthority:false,sourceRequests:0,manifestRequests:manifest.requests,manifest};
 const transport=createOfficialMetadataTransport({fetcher,clock,started:start,maxWall:remaining,maxCalls:60});
 const source=await dryRunMetadata({slot,runId,clock,transport,maxWall:remaining,maxCalls:60,audit:ctx});
 const http=transport.ledger();
 return {state:source.state==='dry_run_metadata_only'&&source.auditCheckpoint?'audit_metadata_measurement':'audit_source_unavailable',slot,runId,sequence,priorRunId:ctx.priorRunId,queueDelayMs:started-slot,startedAt:started,finishedAt:clock(),manifestRequests:manifest.requests,sourceRequests:http.requests,totalRequests:manifest.requests+http.requests,manifest,source,http,dispatch:false,reservationAuthority:false};
}
async function main(){
 const env=process.env,event=JSON.parse(readFileSync(env.GITHUB_EVENT_PATH,'utf8')),folder=join(env.RUNNER_TEMP,'wetternah-source-audit');
 const prior=join(folder,'prior.json'),envelope=existsSync(prior)?JSON.parse(readFileSync(prior,'utf8')):null;
 const r=await runSourceAudit({env,event,priorEnvelope:envelope});
 if(r.dispatch!==false||r.reservationAuthority!==false||r.source?.progressArtifact!=null||r.totalRequests>91)throw Error('unsafe audit result');
 console.log('source-audit-summary '+JSON.stringify({state:r.state,slot:r.slot,runId:r.runId,sequence:r.sequence,priorRunId:r.priorRunId,queueDelayMs:r.queueDelayMs,startedAt:r.startedAt,finishedAt:r.finishedAt,sourceHTTP:r.sourceRequests,manifestHTTP:r.manifestRequests,totalHTTP:r.totalRequests,sourceState:r.source?.state,sourceStopped:r.source?.stopped,httpStopped:r.http?.stopped,manifestStopped:r.manifest?.stopped,scope:r.source?.stateMode,dispatch:false,reservationAuthority:false}));
 for(const row of r.manifest?.rows||[])console.log('source-audit-manifest '+JSON.stringify(row));
 console.log('source-audit-eps-manifest '+JSON.stringify(r.manifest?.eps??{state:'not_checked',provider:'not_checked'}));
 console.log('source-audit-eps-provider '+JSON.stringify(r.source?.eps??{providerCheck:'not_checked'}));
 for(const lane of r.source?.lanes||[]){
  const resolutions=[...new Set(lane.variants.map(x=>x.resolution))],coverage=resolutions.map(res=>{
   const variants=lane.variants.filter(v=>v.resolution===res),complete=variants.filter(v=>v.state==='complete_metadata_inventory');
   const last=variants.at(-1);
   return {resolution:res,highestMetadataCompleteLead:complete.length?Math.max(...complete.map(v=>v.lead)):null,maxRequestedLead:last.lead,maxLeadStatus:last.state,maxLeadPresent:last.present??null,maxLeadObjects:last.objects??null,optional:last.optional??null};
  });
  console.log('source-audit-source '+JSON.stringify({...lane,variants:undefined,coverage,metadataOnly:true}));
 }
 for(const x of r.source?.logs||[])console.log('source-audit-logical '+JSON.stringify(x));
 for(const x of r.http?.logs||[])console.log('source-audit-http '+JSON.stringify(x));
 for(const x of r.manifest?.logs||[])console.log('source-audit-manifest-http '+JSON.stringify(x));
 if(r.state!=='audit_metadata_measurement'||typeof r.source.auditCheckpoint!=='string'||Buffer.byteLength(r.source.auditCheckpoint)>AUDIT_LIMIT||Date.now()-r.slot>=T){process.exitCode=1;return;}
 const body=r.source.auditCheckpoint; // audit-only schema; not production control state
 writeFileSync(join(folder,'checkpoint.json'),body,{flag:'wx'});
 console.log('source-audit-checkpoint '+JSON.stringify({bytes:Buffer.byteLength(body),sequence:r.sequence,runId:r.runId,scope:'read_only_no_reservation_authority'}));
}
if(process.argv[1]&&pathToFileURL(process.argv[1]).href===import.meta.url)await main();
