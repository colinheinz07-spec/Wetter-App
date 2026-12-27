// Phase-2 pure shared metadata checkpoint contract. No I/O or dispatch.
// Prior archive transport must independently verify exact same-repo/workflow/
// main run and digest before these byte/schema checks. Test artifacts are incompatible.
import {createHash} from 'node:crypto';
import {CONTROL_ARTIFACT,readControlArtifact} from './model-source-control-contract.mjs';
const TICK=300000,HOUR=3600000,MAX=CONTROL_ARTIFACT.maxBytesPerArtifact,MAX_GROUPS=12,MAX_ENTRIES=512;
const sha=/^[a-f0-9]{64}$/,keyre=/^[A-Za-z0-9:_.\/-]{1,140}$/;
const providers=['DWD','ECMWF','NOAA'];
const check=(x,msg)=>{if(!x)throw Error(msg)};
const canonical=x=>JSON.stringify(x),hash=x=>createHash('sha256').update(canonical(x)).digest('hex');
const validTime=x=>Number.isSafeInteger(x)&&x>=0&&x<=8640000000000000;
const validSlot=x=>validTime(x)&&x%TICK===0;
const validRun=x=>Number.isSafeInteger(x)&&x>0;
const exactKeys=(v,ks)=>v&&typeof v==='object'&&!Array.isArray(v)&&Object.keys(v).sort().join('|')===[...ks].sort().join('|');
export const PROGRESS_LIMITS=Object.freeze({maxBytes:MAX,maxGroups:MAX_GROUPS,maxEntries:MAX_ENTRIES,ttlMs:HOUR});
export const progressHash=hash;
export const expectedIdentity=entries=>hash(entries.map(e=>[e.provider,e.path,e.run,e.lead,e.part??'']));
const bitsLength=n=>Math.ceil(n/8);
function getBits(hex,n){
 if(typeof hex!=='string'||hex.length!==2*bitsLength(n)||!/^[a-f0-9]+$/.test(hex))throw Error('invalid progress bits');
 const bits=Buffer.from(hex,'hex');if(n%8&&bits.at(-1)&~((1<<(n%8))-1))throw Error('unused progress bits');
 return bits;
}
const isSet=(bits,i)=>Boolean(bits[i>>3]&(1<<(i%8)));
const set=(bits,i)=>{bits[i>>3]|=1<<(i%8)};
const countBits=(bits,n)=>Array.from({length:n},(_,i)=>isSet(bits,i)).filter(Boolean).length;
export function validateProgress(p,now){
 if(!exactKeys(p,['group','provider','run','expected','entries','bits','listing','chain','checkedAt'])||typeof p.group!=='string'||!keyre.test(p.group)||!providers.includes(p.provider)||!validTime(p.run)||p.run>now||!sha.test(p.expected)||!sha.test(p.listing)||!sha.test(p.chain)||!Number.isInteger(p.entries)||p.entries<1||p.entries>MAX_ENTRIES||!validTime(p.checkedAt)||p.checkedAt<p.run||p.checkedAt>now)return false;
 try{return countBits(getBits(p.bits,p.entries),p.entries)>0;}catch{return false;}
}
const project=v=>({schema:1,owner:v.owner,workflow:v.workflow,runId:v.runId,slot:v.slot,createdAt:v.createdAt,cooldown:v.cooldown,attempts:v.attempts});
export function readProgressArtifact({bytes,trustedRunId,slot,now}={}){
 if(typeof bytes!=='string'||Buffer.byteLength(bytes)>MAX||!validRun(trustedRunId)||!validSlot(slot)||!validTime(now)||slot>now)return {state:'state_unavailable'};
 let v;try{v=JSON.parse(bytes)}catch{return {state:'state_invalid'}}
 if(!exactKeys(v,['schema','owner','workflow','runId','slot','createdAt','cooldown','attempts','progress'])||v.schema!==2||!Array.isArray(v.progress)||v.progress.length>MAX_GROUPS||v.progress.some(p=>!validateProgress(p,now))||new Set(v.progress.map(p=>p.group)).size!==v.progress.length)return {state:'state_invalid'};
 const old=readControlArtifact({bytes:JSON.stringify(project(v)),trustedRunId,slot,now});
 if(old.state!=='state_verified')return {state:old.state};
 return {state:'state_verified',stateData:{...old.stateData,schema:2,progress:v.progress.filter(p=>now-p.checkedAt<=HOUR)}};
}
export function makeProgressArtifact({prior,runId,slot,now,cooldown={},progress}={}){
 // Does not mutate/trim any earlier reservation or cooldown, even if stale.
 // A changed/missing progress record is only metadata; unresolved attempts survive.
 if(prior?.state!=='state_verified'||!validRun(runId)||!validSlot(slot)||!validTime(now)||slot>now||now-slot>=TICK||prior.stateData.slot>=slot||prior.stateData.runId===runId||!Array.isArray(progress)||progress.length>MAX_GROUPS||progress.some(p=>!validateProgress(p,now)||now-p.checkedAt>HOUR)||new Set(progress.map(p=>p.group)).size!==progress.length)return {state:'state_invalid'};
 if(Object.keys(cooldown).some(k=>!providers.includes(k)||!validTime(cooldown[k])))return {state:'state_invalid'};
 const v={...prior.stateData,schema:2,runId,slot,createdAt:now,cooldown:Object.fromEntries(providers.map(p=>[p,Math.max(prior.stateData.cooldown[p]??0,cooldown[p]??0)||null])),progress};
 const bytes=JSON.stringify(v);
 if(Buffer.byteLength(bytes)>MAX)return {state:'state_capacity_exceeded'};
 // Recheck projected schema/cap against the next legal slot.
 const check=readProgressArtifact({bytes,trustedRunId:runId,slot:slot+TICK,now:slot+TICK});
 if(check.state!=='state_verified')return {state:'state_invalid'};
 return {state:'state_serialized',bytes,byteLength:Buffer.byteLength(bytes)};
}
// Stable identity must come from an actual complete provider catalog and
// independent immutable/versioned object metadata. Names-only lists cannot
// carry progress between slots; never substitute timestamps we invented.
const identifier=v=>typeof v==='string'&&v.length>=1&&v.length<=160&&/^[\x21-\x7e]+$/.test(v);
function stableRecord(x,e){
 return x&&x.path===e.path&&x.provider===e.provider&&typeof x.origin==='string'&&x.origin.startsWith('https://')&&Number.isSafeInteger(x.indexSize)&&x.indexSize>0&&Number.isSafeInteger(x.dataSize)&&x.dataSize>0&&identifier(x.indexIdentity)&&identifier(x.dataIdentity);
}
const itemIdentity=x=>[x.path,x.origin,x.indexSize,x.indexIdentity,x.dataSize,x.dataIdentity];
function selectedIdentity(entries,byPath,bits){
 const selected=[];
 for(let i=0;i<entries.length;i++)if(isSet(bits,i)){
  const e=entries[i],x=byPath.get(e.path);
  if(!stableRecord(x,e))return null;
  selected.push(itemIdentity(x));
 }
 return hash(selected);
}
export function openSharedProgress({group,provider,run,entries,listing,prior,now}={}){
 if(typeof group!=='string'||!keyre.test(group)||!providers.includes(provider)||!validTime(run)||run>now||!Array.isArray(entries)||!entries.length||entries.length>MAX_ENTRIES||entries.some(e=>e.provider!==provider||e.run!==run||typeof e.path!=='string')||new Set(entries.map(e=>e.path)).size!==entries.length||!validTime(now)||listing?.state!=='complete_catalog'||!Array.isArray(listing.items)||listing.items.length>MAX_ENTRIES*2)return {state:'invalid_catalog'};
 const byPath=new Map();for(const x of listing.items){if(!x||typeof x.path!=='string'||byPath.has(x.path)||!entries.some(e=>e.path===x.path))return {state:'invalid_catalog'};byPath.set(x.path,x);}
 const expected=expectedIdentity(entries);
 let bits=Buffer.alloc(bitsLength(entries.length)),chain=hash(['initial',expected]),reused=0,reason='no_prior';
 if(prior){
  reason='prior_invalid_or_changed';
  if(validateProgress(prior,now)&&prior.group===group&&prior.provider===provider&&prior.run===run&&prior.expected===expected&&prior.entries===entries.length&&now-prior.checkedAt<=HOUR){
   const b=getBits(prior.bits,entries.length);
   if(selectedIdentity(entries,byPath,b)===prior.listing){bits=b;chain=prior.chain;reused=countBits(bits,entries.length);reason='stable_identity_verified';}
  }
 }
 return {state:'progress_open',group,provider,run,entries,byPath,expected,bits,chain,reused,reason,priorCheckedAt:reused?prior.checkedAt:null,newChecks:0};
}
export function addCheckedMetadata(p,entry,result,now){
 if(p?.state!=='progress_open'||!validTime(now)||now<p.run)return {state:'invalid_progress'};
 const i=p.entries.findIndex(e=>e.path===entry?.path);
 if(i<0||isSet(p.bits,i))return {state:'duplicate_or_unknown_entry'};
 const e=p.entries[i],x=p.byPath.get(e.path);
 if(!x||result?.state!=='parsed_index'||result?.entry?.path!==e.path||result?.entry?.run!==e.run||result?.entry?.lead!==e.lead||result?.entry?.provider!==e.provider||result?.entry?.part!==e.part||result?.origin!==x.origin||!result.objectSizeConfirmed||!result.transportSizeConfirmed||!sha.test(result.sha256))return {state:'unproven_index'};
 // Real adapter must return evidence for the same catalog object lengths.
 // The existing paired parsers validate those lengths at parse time.
 if(result.indexSize!==x.indexSize||result.dataSize!==x.dataSize)return {state:'object_identity_mismatch'};
 set(p.bits,i);p.chain=hash([p.chain,i,result.sha256,itemIdentity(x)]);p.newChecks++;p.checkedAt=now;return {state:'metadata_recorded'};
}
export function progressHas(p,entry){const i=p?.entries?.findIndex(e=>e.path===entry.path)??-1;return p?.state==='progress_open'&&i>=0&&isSet(p.bits,i);}
export function finishSharedProgress(p,now){
 if(p?.state!=='progress_open'||!validTime(now)||now<p.run)return {state:'invalid_progress'};
 const count=countBits(p.bits,p.entries.length),listing=selectedIdentity(p.entries,p.byPath,p.bits);
 if(!count)return {state:'empty_progress',count};
 if(!listing)return {state:'unstable_listing_identity',count};
 // A rechecked stable catalog validates that prior per-object identities
 // still exist but cannot refresh original index verification forever.
 const checkedAt=Math.min(p.priorCheckedAt??now,p.checkedAt??now);
 return {state:'progress_serializable',count,record:{group:p.group,provider:p.provider,run:p.run,expected:p.expected,entries:p.entries.length,bits:p.bits.toString('hex'),listing,chain:p.chain,checkedAt}};
}
