// Bounded GET/HEAD-only official-provider metadata transport for read-only
// dry run. No token, credentials, POST, redirects, artifact, or dispatch.
// The real HTTP budget counts every operation including pair HEADs.
import {indexAndObject} from './paired-source-metadata.mjs';
const DWD='https://opendata.dwd.de/weather/nwp/v1/m/';
const ECMWF='https://data.ecmwf.int/forecasts/';
const NOAA='https://noaa-gfs-bdp-pds.s3.amazonaws.com/';
const MAX_CALLS=60,MAX_WALL=90000,MAX_SINGLE=8000;
const maxBody={dwd:131072,ecmwf:262144,noaa:1048576,index:2097152};
const official=['DWD','ECMWF','NOAA'];
const pos=n=>Number.isSafeInteger(n)&&n>0;
const none=(error,extra={})=>({status:0,error,...extra});
function intHeader(v){return typeof v==='string'&&/^\d+$/.test(v)&&pos(Number(v))?Number(v):null;}
function etag(v){return typeof v==='string'&&/^"[^"\x00-\x1f\x7f]{1,126}"$/.test(v)?v:null;}
function modified(v){return typeof v==='string'&&v.length<=80&&Number.isFinite(Date.parse(v))?v:null;}
function retryAfter(v,now){
 if(typeof v!=='string'||!v.trim())return null;
 const n=/^\d+$/.test(v)?now+Number(v)*1000:Date.parse(v);
 return Number.isSafeInteger(n)&&n>=now&&n<=8640000000000000?n:null;
}
export function officialMetadataURL(provider,url,method='GET'){
 if(!official.includes(provider)||!['GET','HEAD'].includes(method)||typeof url!=='string'||url.length>600)return false;
 let u;try{u=new URL(url)}catch{return false}
 if(u.protocol!=='https:'||u.port||u.username||u.password||u.hash)return false;
 if(provider==='DWD')return method==='GET'&&u.origin==='https://opendata.dwd.de'&&!u.search&&(/^\/weather\/nwp\/v1\/m\/icon-(?:d2(?:-ruc)?|eu)\/p\/[A-Z0-9_]+\/r\/\d{4}-\d{2}-\d{2}T\d{2}%3A00\/s\/$/.test(u.pathname)||/^\/weather\/nwp\/v1\/m\/icon-d2-eps\/p\/T_2M\/r\/\d{4}-\d{2}-\d{2}T\d{2}%3A00\/e\/(?:0[1-9]|1\d|20)\/s\/$/.test(u.pathname))&&url===u.href;
 if(provider==='ECMWF'){
  // First measurement checks the official primary only. No automatic
  // fallback/mirror retry; a missing primary is not all-mirror absence.
  if(u.origin!=='https://data.ecmwf.int'||u.search||url!==u.href)return false;
  const m=/^\/forecasts\/(\d{8})\/(00|06|12|18)z\/(ifs|aifs-single|aifs-ens)\/(0p1|0p25)\/(oper|enfo)\/(.*)$/.exec(u.pathname);
  if(!m||m[3]!=='ifs'&&m[4]!=='0p25'||(m[3]==='aifs-ens')!==(m[5]==='enfo'))return false;
  if(!m[6])return method==='GET';
  const f=/^(\d{12})00-(\d{1,3})h-(oper|enfo)-(fc|cf)(?:-(sfc|pl))?\.(index|grib2)$/.exec(m[6]);
  if(!f||f[1]!==m[1]+m[2]+'00'||f[3]!==m[5]||f[4]!== (m[5]==='enfo'?'cf':'fc')||Boolean(f[5])!==(m[4]==='0p1')||Number(f[2])>384)return false;
  return f[6]==='index'||method==='HEAD';
 }
 if(u.origin!=='https://noaa-gfs-bdp-pds.s3.amazonaws.com'||url!==u.href)return false;
 if(u.pathname==='/'){
  if(method!=='GET'||[...u.searchParams.keys()].join(',')!=='list-type,prefix'||u.searchParams.get('list-type')!=='2')return false;
  return /^gfs\.\d{8}\/(00|06|12|18)\/atmos\/gfs\.t\1z\.pgrb2\.0p25\.f$/.test(u.searchParams.get('prefix')||'');
 }
 const n=/^\/gfs\.\d{8}\/(00|06|12|18)\/atmos\/gfs\.t\1z\.pgrb2\.0p25\.f(\d{3})(\.idx)?$/.exec(u.pathname);
 return !u.search&&!!n&&Number(n[2])<=384&&(method==='HEAD'||Boolean(n[3]));
}
export async function boundedMetadataBody(res,cap){
 const len=intHeader(res.headers.get('content-length'));
 if(len!==null&&len>cap)throw Error('body_size_cap');
 if(!res.body?.getReader)throw Error('missing_body');
 const reader=res.body.getReader(),chunks=[];let total=0;
 try{for(;;){const x=await reader.read();if(x.done)break;if(!(x.value instanceof Uint8Array))throw Error('invalid_body');total+=x.value.length;if(total>cap){await reader.cancel();throw Error('body_size_cap');}chunks.push(Buffer.from(x.value));}}
 finally{reader.releaseLock();}
 if(len!==null&&len!==total)throw Error('body_length_mismatch');
 const bytes=Buffer.concat(chunks,total);
 let body;try{body=new TextDecoder('utf-8',{fatal:true}).decode(bytes);}catch{throw Error('bad_utf8')}
 return {body,bytes:total};
}
export function createOfficialMetadataTransport({fetcher=fetch,clock=()=>Date.now(),started=clock(),maxCalls=MAX_CALLS,maxWall=MAX_WALL}={}){
 if(!Number.isInteger(maxCalls)||maxCalls<1||maxCalls>MAX_CALLS||!Number.isInteger(maxWall)||maxWall<1||maxWall>MAX_WALL)throw Error('invalid transport budget');
 const logs=[],blocked=new Map(),deadline=started+maxWall;let used=0,stopped=null;
 async function request(provider,url,method,cap,opts={},accept='text/plain'){
  const now=clock(),until=Math.min(deadline,opts.deadline??deadline);
  if(blocked.has(provider))return none('provider_blocked',{stopProvider:true,retryAfterUntil:blocked.get(provider)});
  if(stopped||used>=maxCalls||now>=until||now<started){stopped=used>=maxCalls?'http_call_cap':'http_deadline';return none(stopped,{globalStop:true});}
  if(!officialMetadataURL(provider,url,method))return none('official_url_refused',{stopProvider:true});
  used++;const entry={provider,url,method,startedAt:now};
  const timer=AbortSignal.timeout(Math.max(1,Math.min(MAX_SINGLE,until-now))),signal=opts.signal?AbortSignal.any([opts.signal,timer]):timer;
  let result;
  try{
   const r=await fetcher(url,{method,signal,redirect:'manual',credentials:'omit',cache:'no-store',headers:{Accept:accept,'Accept-Encoding':'identity','User-Agent':'WetterNah-readonly-metadata/1.0'}});
   const finish=clock(),status=r.status,ra=retryAfter(r.headers.get('retry-after'),finish);
   if(!Number.isInteger(status)){result=none('invalid_status',{stopProvider:true});}
   else if(status>=300&&status<400){result={status,error:'redirect_refused',stopProvider:true};}
   else if(r.redirected||r.url!==url){result={status,error:'response_url_mismatch',stopProvider:true};}
   else if([401,403,429].includes(status)||status>=500){result={status,stopProvider:true,retryAfterUntil:ra??finish+([401,403].includes(status)?900000:300000)};}
   else if(status!==200){result={status,finalUrl:r.url};}
   else if(r.headers.get('content-encoding')&&!/^identity$/i.test(r.headers.get('content-encoding'))){result=none('encoded_body_refused',{stopProvider:true});}
   else{
    const meta={status,finalUrl:r.url,size:intHeader(r.headers.get('content-length')),etag:etag(r.headers.get('etag')),lastModified:modified(r.headers.get('last-modified'))};
    result=method==='HEAD'?meta:{...meta,...await boundedMetadataBody(r,cap)};
   }
  }catch(e){result=none(signal.aborted?'request_timeout':['body_size_cap','body_length_mismatch','missing_body','invalid_body','bad_utf8'].includes(e?.message)?e.message:'transport_error',{stopProvider:true});}
  if(result.stopProvider)blocked.set(provider,result.retryAfterUntil??clock()+300000);
  if(clock()>=until){stopped='http_deadline';result={...result,globalStop:true};}
  logs.push({...entry,finishedAt:clock(),status:result.status,error:result.error??null,bytes:result.bytes??null});
  return result;
 }
 const directory=(d,o)=>request('DWD',d.url,'GET',maxBody.dwd,o,'text/html');
 async function catalog(g,o){
  const first=g.entries[0];if(!first||g.entries.some(e=>e.provider!==g.provider))return none('invalid_group');
  if(g.provider==='ECMWF'){
   const prefix=first.path.slice(0,first.path.lastIndexOf('/')+1),url=ECMWF+prefix;
   if(g.entries.some(e=>!e.path.startsWith(prefix)))return none('invalid_group');
   const r=await request('ECMWF',url,'GET',maxBody.ecmwf,o,'text/plain');
   if(r.status!==200||r.error)return r;
   const parsed=parseECMWFListing(g,r.body);
   return {...r,body:undefined,...parsed};
  }
  if(g.provider==='NOAA'){
   const p=first.path.replace(/\d{3}$/,''),q=new URLSearchParams({'list-type':'2',prefix:p}),url=NOAA+'?'+q;
   if(g.entries.some(e=>!e.path.startsWith(p)))return none('invalid_group');
   const r=await request('NOAA',url,'GET',maxBody.noaa,o,'application/xml');
   if(r.status!==200||r.error)return r;
   return {...r,body:undefined,...parseNOAAListing(g,p,r.body)};
  }
  return none('unsupported_catalog_provider');
 }
 async function index(e,x,o){
  // Primary names-only ECMWF catalog requires two HEADs first. They count
  // against the same hard budget. No alternative host or unbudgeted retry.
  const origin=e.provider==='ECMWF'?ECMWF:e.provider==='NOAA'?NOAA:null;
  if(!origin||x.origin!==origin)return none('origin_mismatch');
  const pair=indexAndObject(e,origin);
  if(x.indexUrl!==pair.index||x.dataUrl!==pair.data)return none('pair_mismatch');
  let meta=x;
  if(e.provider==='ECMWF'){
   const i=await request(e.provider,pair.index,'HEAD',0,o);
   if(i.status!==200||i.error||i.globalStop)return i;
   if(!pos(i.size)||!(i.etag||i.lastModified))return {status:200,error:'missing_object_identity_or_size'};
   const d=await request(e.provider,pair.data,'HEAD',0,o);
   if(d.status!==200||d.error||d.globalStop)return d;
   if(!pos(d.size)||!(d.etag||d.lastModified))return {status:200,error:'missing_object_identity_or_size'};
   meta={...x,indexSize:i.size,dataSize:d.size,indexIdentity:i.etag?'etag:'+i.etag:null,dataIdentity:d.etag?'etag:'+d.etag:null,indexETag:i.etag,indexModified:i.lastModified,dataETag:d.etag,dataModified:d.lastModified};
  }
  if(!pos(meta.indexSize)||!pos(meta.dataSize)||!(meta.indexETag||meta.indexModified)||!(meta.dataETag||meta.dataModified))return {status:200,error:'missing_object_identity_or_size'};
  const r=await request(e.provider,pair.index,'GET',maxBody.index,o);
  if(r.status!==200||r.error||r.globalStop)return r;
  if(r.bytes!==meta.indexSize||(meta.indexETag?r.etag!==meta.indexETag:r.lastModified!==meta.indexModified))return {status:200,error:'index_object_changed'};
  return {...r,objectMetadata:meta};
 }
 return {directory,catalog,index,canVerifyObjectMetadata:true,ledger:()=>({startedAt:started,finishedAt:clock(),requests:used,stopped,logs:[...logs],providerBlocked:[...blocked.keys()],primaryECMWFOnly:true})};
}
function namedCatalogCounts(items,catalogForecastNames,unrelatedObjectNames=0){
 const indexNamesPresent=items.filter(x=>x.indexPresent).length,dataNamesPresent=items.filter(x=>x.dataPresent).length;
 return {expectedPairs:items.length,indexNamesPresent,dataNamesPresent,namedPairsPresent:items.filter(x=>x.indexPresent&&x.dataPresent).length,expectedNamedObjectsPresent:indexNamesPresent+dataNamesPresent,catalogForecastNames,unrelatedObjectNames,metadataOnly:true};
}
export function parseECMWFListing(group,body){
 if(typeof body!=='string'||!body.endsWith('\n')||Buffer.byteLength(body)>maxBody.ecmwf)return {complete:false,items:[],catalogError:'truncated_or_size'};
 const first=group?.entries?.[0],stem=first?.path?.split('/').at(-1);
 const id=/^(\d{14})-(?:0|[1-9]\d{0,2})h-(oper|enfo)-(fc|cf)(?:-(sfc|pl))?$/.exec(stem||'');
 if(!id||group.entries.some(e=>e.provider!=='ECMWF'||e.run!==first.run||e.path.slice(0,e.path.lastIndexOf('/'))!==first.path.slice(0,first.path.lastIndexOf('/'))))return {complete:false,items:[],catalogError:'wrong_catalog_identity'};
 const names=new Set(),seen=new Set();let unrelated=0;
 for(const line of body.replace(/\r?\n$/,'').split(/\r?\n/)){
  // Actual IFS 12Z 0.25 oper catalog (27 Dec 19:xxZ) contained only
  // 20261227120000-360h-oper-tf.bufr. This is unrelated track metadata,
  // not a forecast GRIB or index, and cannot satisfy any required object.
  if(seen.has(line))return {complete:false,items:[],catalogError:'malformed_or_duplicate_catalog'};
  seen.add(line);
  if(first.path.includes('/ifs/0p25/oper/')&&id[2]==='oper'&&id[3]==='fc'&&!id[4]&&line===id[1]+'-360h-oper-tf.bufr'){unrelated++;continue;}
  const f=/^(\d{14})-(0|[1-9]\d{0,2})h-(oper|enfo)-(fc|cf)(?:-(sfc|pl))?\.(grib2|index)$/.exec(line);
  if(!f||f[1]!==id[1]||Number(f[2])>384||f[3]!==id[2]||f[4]!==id[3]||Boolean(f[5])!==Boolean(id[4]))return {complete:false,items:[],catalogError:'malformed_or_duplicate_catalog'};
  names.add(line);
 }
 const items=group.entries.map(e=>{
  const pair=indexAndObject(e,ECMWF),i=pair.index.split('/').at(-1),d=pair.data.split('/').at(-1);
  return {path:e.path,provider:'ECMWF',origin:ECMWF,indexUrl:pair.index,dataUrl:pair.data,indexPresent:names.has(i),dataPresent:names.has(d),indexSize:null,dataSize:null,indexIdentity:null,dataIdentity:null};
 });
 return {complete:true,items,catalogKind:'names_only_no_stable_identities',catalogCounts:namedCatalogCounts(items,names.size,unrelated)};
}
function xmlText(s){
 if(typeof s!=='string'||s.includes('<')||s.includes('>')||/&(?!(amp|quot|apos|lt|gt);)/.test(s))throw Error('invalid_xml_entity');
 return s.replace(/&(?:amp|quot|apos|lt|gt);/g,x=>({'&amp;':'&','&quot;':'"','&apos;':"'",'&lt;':'<','&gt;':'>'}[x]));
}
const tag=(s,name)=>{const a=[...s.matchAll(new RegExp('<'+name+'>([^<]*)<\\/'+name+'>','g'))];if(a.length!==1)throw Error('invalid_xml_tag');return xmlText(a[0][1]);};
export function parseNOAAListing(group,prefix,body){
 try{
  if(typeof body!=='string'||Buffer.byteLength(body)>maxBody.noaa||/<!DOCTYPE|<!ENTITY/i.test(body)||!/^\s*(?:<\?xml[^?]*\?>\s*)?<ListBucketResult(?: xmlns="http:\/\/s3\.amazonaws\.com\/doc\/2006-03-01\/")?>[\s\S]*<\/ListBucketResult>\s*$/.test(body))throw Error('malformed_xml');
  if(tag(body,'Name')!=='noaa-gfs-bdp-pds'||tag(body,'Prefix')!==prefix||tag(body,'IsTruncated')!=='false')throw Error('wrong_or_truncated_catalog');
  const contents=[...body.matchAll(/<Contents>([\s\S]*?)<\/Contents>/g)],declared=tag(body,'KeyCount');
  if(!/^\d+$/.test(declared)||Number(declared)!==contents.length||contents.length>1000)throw Error('catalog_count');
  const objects=new Map();
  for(const [,c] of contents){
   const key=tag(c,'Key'),size=intHeader(tag(c,'Size')),id=etag(tag(c,'ETag')),last=modified(tag(c,'LastModified'));
   if(!key.startsWith(prefix)||objects.has(key)||!pos(size)||!(id||last))throw Error('invalid_or_duplicate_object');
   objects.set(key,{size,etag:id,lastModified:last});
  }
  const items=group.entries.map(e=>{
   const pair=indexAndObject(e,NOAA),i=objects.get(e.path+'.idx'),d=objects.get(e.path);
   return {path:e.path,provider:'NOAA',origin:NOAA,indexUrl:pair.index,dataUrl:pair.data,indexPresent:!!i,dataPresent:!!d,indexSize:i?.size??null,dataSize:d?.size??null,indexETag:i?.etag??null,dataETag:d?.etag??null,indexModified:i?.lastModified??null,dataModified:d?.lastModified??null,indexIdentity:i?.etag?'etag:'+i.etag:null,dataIdentity:d?.etag?'etag:'+d.etag:null};
  });
  const expectedNames=items.reduce((n,x)=>n+Number(x.indexPresent)+Number(x.dataPresent),0);
  return {complete:true,items,catalogKind:'S3_complete_listing',catalogCounts:namedCatalogCounts(items,expectedNames,objects.size-expectedNames)};
 }catch(e){return {complete:false,items:[],catalogError:e.message};}
}