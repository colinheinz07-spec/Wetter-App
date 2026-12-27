import {createHash} from 'node:crypto';
const SHA=/^[a-f0-9]{40}$/;const MAX_BYTES=512*1024;
const allowed=/^(main\/data\/[a-z0-9-]+\.meta\.json|generated-[a-z0-9-]+\/(?:point-index\.json|index\.json|warning-bundle\/(?:index|unavailable)\.json))$/;
const failed=(status=503)=>({ok:false,status,json:async()=>{throw Error('metadata unavailable')}});
// Non-mutating read through the official authenticated repository API when raw
// metadata transport is unavailable. The content is small, byte-verified and
// bound to an immutable commit, not a mutable branch URL or stale cache.
export function publicationReader({repo,token,fetcher=fetch,log=()=>{},maxFallback=24}){
 if(!Number.isInteger(maxFallback)||maxFallback<0||maxFallback>30||repo!=='colinheinz07-spec/Wetter-App'||!token)throw Error('invalid publication reader');
 const refs=new Map();let fallbackCount=0;
 const api=async path=>fetcher('https://api.github.com/repos/'+repo+'/'+path,{cache:'no-store',redirect:'error',signal:AbortSignal.timeout(10000),headers:{Authorization:'Bearer '+token,Accept:'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28'}});
 const revision=branch=>{if(!refs.has(branch))refs.set(branch,(async()=>{const r=await api('git/ref/heads/'+branch);if(!r.ok||r.headers.get('x-ratelimit-remaining')!==null&&Number(r.headers.get('x-ratelimit-remaining'))<=100)throw Error('ref unavailable');const x=await r.json();if(x.ref!=='refs/heads/'+branch||x.object?.type!=='commit'||!SHA.test(x.object.sha))throw Error('ref malformed');return x.object.sha})());return refs.get(branch)};
 async function fallback(path){
  if(fallbackCount>=maxFallback)return failed();fallbackCount++;
  try{
   const [branch,...parts]=path.split('/'),file=parts.join('/'),commit=await revision(branch);const r=await api('contents/'+file+'?ref='+commit);
   if(!r.ok||r.headers.get('x-ratelimit-remaining')!==null&&Number(r.headers.get('x-ratelimit-remaining'))<=100)return failed();
   const x=await r.json();if(x.type!=='file'||x.path!==file||x.encoding!=='base64'||!SHA.test(x.sha)||!Number.isSafeInteger(x.size)||x.size<=0||x.size>MAX_BYTES||typeof x.content!=='string'||x.content.length>Math.ceil(MAX_BYTES*4/3)+20000)throw Error('metadata shape');
   const encoded=x.content.replace(/\s/g,'');if(!/^[A-Za-z0-9+/]+={0,2}$/.test(encoded)||encoded.length%4)throw Error('metadata encoding');const b=Buffer.from(encoded,'base64');
   if(b.length!==x.size||createHash('sha1').update('blob '+b.length+'\0').update(b).digest('hex')!==x.sha)throw Error('metadata digest');
   const value=JSON.parse(b.toString('utf8'));if(!value||typeof value!=='object'||Array.isArray(value))throw Error('metadata JSON');
   // Re-read the exact branch ref: a publication occurring between reference
   // and content lookup is unknown, never stale-as-current. No extra recovery POST.
   const current=await api('git/ref/heads/'+branch);if(!current.ok||current.headers.get('x-ratelimit-remaining')!==null&&Number(current.headers.get('x-ratelimit-remaining'))<=100)return failed();const head=await current.json();if(head.ref!=='refs/heads/'+branch||head.object?.type!=='commit'||head.object.sha!==commit){refs.delete(branch);return failed()}
   log({kind:'model-publication-transport-recovery',path,commit,blob:x.sha,bytes:b.length});return {ok:true,status:200,json:async()=>value};
  }catch{return failed()}
 }
 return async(path,slot)=>{
  if(!allowed.test(path)||!Number.isSafeInteger(slot))return failed(400);
  let r;try{r=await fetcher('https://raw.githubusercontent.com/'+repo+'/'+path+'?hourly='+slot,{cache:'no-store',redirect:'error',signal:AbortSignal.timeout(10000)});}catch{return fallback(path)}
  // Deliberately do not substitute on access denial, rate-limit or Retry-After.
  if(r.status===503&&!r.headers.get('retry-after'))return fallback(path);
  return r;
 };
}
