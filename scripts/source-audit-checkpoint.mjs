// Audit-only continuation envelope. Deliberately incompatible with every
// model control/reservation artifact. No publication or dispatch authority.
import {validateProgress,PROGRESS_LIMITS} from './source-progress-ledger.mjs';
const T=300000,H=3600000,MAX=12288;
const providers=['DWD','ECMWF','NOAA'],sha=/^[a-f0-9]{40}$/,digest=/^[a-f0-9]{64}$/;
export const AUDIT_LIMIT=MAX,AUDIT_SCHEMA='wetternah-source-audit-v1',AUDIT_SCOPE='read_only_no_reservation_authority';
const time=x=>Number.isSafeInteger(x)&&x>=0&&x<=8640000000000000;
const slotTime=x=>time(x)&&x%T===0;
const id=x=>Number.isSafeInteger(x)&&x>0;
const keys=(v,k)=>v&&typeof v==='object'&&!Array.isArray(v)&&Object.keys(v).sort().join('|')===[...k].sort().join('|');
export const auditArtifactName=(seq,run)=>{if(!Number.isInteger(seq)||seq<1||seq>3||!id(run))throw Error('invalid audit name');return AUDIT_SCHEMA+'-'+seq+'-'+run;};
export function auditContext({slot,now,runId,head,sequence,priorRunId,priorEnvelope}={}){
 if(!slotTime(slot)||!time(now)||now<slot||now-slot>=T||new Date(slot).getUTCMinutes()!==sequence*5||!id(runId)||!sha.test(head||'')||!Number.isInteger(sequence)||sequence<1||sequence>3)return {state:'invalid_or_expired_audit'};
 if(sequence===1){
  if(priorRunId!=null||priorEnvelope!=null)return {state:'invalid_bootstrap'};
  return {state:'audit_bootstrap',slot,runId,head,sequence,priorRunId:null,cooldown:{DWD:null,ECMWF:null,NOAA:null},progress:[],reservationAuthority:false};
 }
 if(!id(priorRunId)||priorRunId===runId||!keys(priorEnvelope,['scope','priorRunId','artifactId','archiveDigest','verifiedAt','body'])||priorEnvelope.scope!=='verified_audit_transport_only'||priorEnvelope.priorRunId!==priorRunId||!id(priorEnvelope.artifactId)||!digest.test(priorEnvelope.archiveDigest||'')||!time(priorEnvelope.verifiedAt)||priorEnvelope.verifiedAt<slot||priorEnvelope.verifiedAt>now||typeof priorEnvelope.body!=='string'||Buffer.byteLength(priorEnvelope.body)>MAX)return {state:'audit_prior_unavailable'};
 let p;try{p=JSON.parse(priorEnvelope.body)}catch{return {state:'audit_prior_invalid'}}
 if(!keys(p,['schema','scope','reservationAuthority','runId','head','slot','sequence','createdAt','cooldown','progress'])||p.schema!==AUDIT_SCHEMA||p.scope!==AUDIT_SCOPE||p.reservationAuthority!==false||p.runId!==priorRunId||p.head!==head||p.slot!==slot-T||p.sequence!==sequence-1||!time(p.createdAt)||p.createdAt<p.slot||p.createdAt-p.slot>=T||p.createdAt>now||!keys(p.cooldown,providers)||providers.some(x=>p.cooldown[x]!==null&&!time(p.cooldown[x]))||!Array.isArray(p.progress)||p.progress.length>PROGRESS_LIMITS.maxGroups||p.progress.some(x=>!validateProgress(x,p.createdAt))||new Set(p.progress.map(x=>x.group)).size!==p.progress.length)return {state:'audit_prior_invalid'};
 return {state:'audit_prior_verified_read_only',slot,runId,head,sequence,priorRunId,cooldown:p.cooldown,progress:p.progress.filter(x=>now-x.checkedAt<=H),reservationAuthority:false};
}
export function makeAuditCheckpoint(ctx,{now,cooldown={},progress}={}){
 if(!['audit_bootstrap','audit_prior_verified_read_only'].includes(ctx?.state)||ctx.reservationAuthority!==false||!id(ctx.runId)||!sha.test(ctx.head||'')||!Number.isInteger(ctx.sequence)||ctx.sequence<1||ctx.sequence>3||!keys(ctx.cooldown,providers)||providers.some(p=>ctx.cooldown[p]!==null&&!time(ctx.cooldown[p]))||!slotTime(ctx.slot)||new Date(ctx.slot).getUTCMinutes()!==ctx.sequence*5||!time(now)||now<ctx.slot||now-ctx.slot>=T||!Array.isArray(progress)||progress.length>PROGRESS_LIMITS.maxGroups||progress.some(x=>!validateProgress(x,now)||now-x.checkedAt>H)||new Set(progress.map(x=>x.group)).size!==progress.length||Object.keys(cooldown).some(k=>!providers.includes(k)||!time(cooldown[k])))return {state:'audit_checkpoint_invalid'};
 const q={schema:AUDIT_SCHEMA,scope:AUDIT_SCOPE,reservationAuthority:false,runId:ctx.runId,head:ctx.head,slot:ctx.slot,sequence:ctx.sequence,createdAt:now,cooldown:Object.fromEntries(providers.map(p=>[p,Math.max(ctx.cooldown[p]??0,cooldown[p]??0)||null])),progress};
 const bytes=JSON.stringify(q);
 return Buffer.byteLength(bytes)<=MAX?{state:'audit_checkpoint_serialized',bytes,byteLength:Buffer.byteLength(bytes),reservationAuthority:false}:{state:'audit_checkpoint_capacity_exceeded'};
}
