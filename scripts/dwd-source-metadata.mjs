// Pure offline DWD directory metadata adapter. No network, imports, or dispatch.
// Sequences correspond to ingest-icon.py, icon-freshness.py,
// ingest-native-maps.py:germany_hours, ingest-icon-points.py,
// ingest-ruc-live.py, ingest-ruc-hail.py. Metadata never proves GRIB correctness.
import {createHash} from 'node:crypto';
const ROOT='https://opendata.dwd.de/weather/nwp/v1/m/';
const H=3600000;
const CORE=['T_2M','TD_2M','U_10M','V_10M','PMSL','TOT_PREC','CLCT'];
const RUC=['T_2M','TD_2M','U_10M','V_10M','PMSL','RELHUM_2M','CLCT'];
const range=(last,step=1,start=0)=>Array.from({length:Math.floor((last-start)/step)+1},(_,i)=>start+i*step);
const stamp=run=>new Date(run).toISOString().slice(0,16);
export const dwdDirectory=(model,field,run)=>ROOT+model+'/p/'+field+'/r/'+encodeURIComponent(stamp(run))+'/s/';
const filename=lead=>'PT'+String(lead).padStart(3,'0')+'H00M.grib2';
const sha=bytes=>createHash('sha256').update(bytes).digest('hex');
export function dwdExpectedMetadata(lane,lead) {
 const {workflow,product,candidateRun:run}=lane||{};
 if(!Number.isSafeInteger(run)||run%H!==0||run<0||!Number.isInteger(lead))throw Error('invalid DWD run or lead');
 const model=product?.replace(/-de$/,'');
 let fields,hours,optional=[];
 if(model==='icon-d2-ruc'){
  if(workflow==='ruc-live.yml'&&lead===0){fields=RUC;hours=[0];optional=[{field:'VMAX_10M',run,lead:0},{field:'VMAX_10M',run:run-H,lead:1}];}
  else if(workflow==='ruc-hail.yml'&&lead===27){fields=['DEMAX_HAIL_S'];hours=range(27);}
  else throw Error('unsupported DWD RUC lane');
 } else {
  if(!['icon-d2','icon-eu'].includes(model)||run%(3*H))throw Error('unsupported DWD cycle');
  fields=CORE;
  if(['icon-hourly.yml','native-points.yml'].includes(workflow)&&product===model){
   if(lead<27||lead>48||model==='icon-eu'&&run%(6*H)!==0&&lead!==48)throw Error('unsupported ICON hourly prefix');
   hours=range(lead);
  } else if(['icon-data.yml','native-maps.yml'].includes(workflow)){
   if(model==='icon-eu'&&(lead!==120||run%(6*H)!==0)||model==='icon-d2'&&lead!==48||workflow==='icon-data.yml'&&product!==model)throw Error('unsupported ICON full cycle');
   if(workflow==='native-maps.yml'&&product.endsWith('-de'))hours=model==='icon-d2'?range(48):[...range(78),...range(120,3,81)];
   else hours=range(lead,model==='icon-d2'?3:6);
  }else throw Error('unsupported DWD lane');
 }
 const dirs=[...fields.map(field=>({field,run,leads:hours})),...['CLON','CLAT'].map(field=>({field,run,leads:[0]}))].map(d=>({...d,url:dwdDirectory(model,d.field,d.run),filenames:d.leads.map(filename)}));
 const urls=dirs.flatMap(d=>d.filenames.map(n=>d.url+n)).sort();
 return {model,run,lead,dirs,objects:urls.length,digest:sha(urls.join('\n')),optional:optional.map(d=>({...d,url:dwdDirectory(model,d.field,d.run)+filename(d.lead)})),coordinateFallback:'not_attested'};
}
export function parseDwdDirectory({requestedUrl,finalUrl,body}={}){
 // Apache DWD v1 response has absolute identity in both title and h1,
 // relative filename links and CRLF rows. Validate actual redirected URL
 // separately; do not silently use a different run, field, or mirror.
 if(typeof requestedUrl!=='string'||requestedUrl!==finalUrl||!requestedUrl.startsWith(ROOT))return {state:'invalid_identity'};
 let path;try{path=decodeURIComponent(new URL(requestedUrl).pathname);}catch{return {state:'invalid_identity'}}
 if(!/^\/weather\/nwp\/v1\/m\/icon-(?:d2(?:-ruc)?|eu)\/p\/[A-Z0-9_]+\/r\/\d{4}-\d{2}-\d{2}T\d{2}:00\/s\/$/.test(path)&&!/^\/weather\/nwp\/v1\/m\/icon-d2-eps\/p\/T_2M\/r\/\d{4}-\d{2}-\d{2}T\d{2}:00\/e\/(?:0[1-9]|1\d|20)\/s\/$/.test(path))return {state:'invalid_identity'};
 if(typeof body!=='string'||Buffer.byteLength(body)>131072) return {state:'invalid_listing'};
 const match=/^<html>\s*<head><title>Index of ([^<]+)<\/title><\/head>\s*<body>\s*<h1>Index of ([^<]+)<\/h1><hr><pre><a href="\.\.\/">\.\.\/<\/a>\s*([\s\S]*?)<\/pre><hr><\/body>\s*<\/html>\s*$/.exec(body);
 if(!match)return {state:'invalid_listing'};
 if(match[1]!==path||match[2]!==path)return {state:'invalid_identity'};
 const seen=new Set(),rows=[];
 for(const raw of match[3].split(/\r?\n/)){
  if(!raw.trim())continue;
  const row=/^<a href="(PT(\d{3})H00M\.grib2)">([^<]+)<\/a>\s+(\d{2}-[A-Za-z]{3}-\d{4} \d{2}:\d{2}:\d{2})\s+(\d+)\s*$/.exec(raw);
  if(!row||row[1]!==row[3]||!Number.isSafeInteger(Number(row[5]))||Number(row[5])<=0)return {state:'invalid_listing'};
  const n=Number(row[2]);if(seen.has(n))return {state:'duplicate_object'};
  seen.add(n);rows.push({lead:n,filename:row[1],size:Number(row[5]),lastModified:row[4]});
 }
 return {state:'parsed_directory',requestedUrl,sha256:sha(body),rows};
}
export function dwdMetadataCoverage(expected,listings){
 // This is a directory-only coverage result, deliberately not the
 // complete_inventory preflight attestation: decoding and static-grid UUID
 // checks remain inside the existing importer, and transport is not wired.
 if(!expected||!Array.isArray(listings))return {state:'invalid_metadata'};
 const byURL=new Map();
 for(const p of listings){
  if(p?.state!=='parsed_directory'||byURL.has(p.requestedUrl))return {state:'invalid_metadata'};
  byURL.set(p.requestedUrl,p);
 }
 let present=0,missing=[];
 for(const d of expected.dirs){
  const found=new Set(byURL.get(d.url)?.rows?.map(r=>r.filename)||[]);
  for(const name of d.filenames)found.has(name)?present++:missing.push(d.url+name);
 }
 if(byURL.size>expected.dirs.length||[...byURL.keys()].some(url=>!expected.dirs.some(d=>d.url===url)))return {state:'invalid_metadata'};
 return {state:missing.length?'pending_metadata_inventory':'complete_metadata_inventory',objects:expected.objects,present,missing,expectedObjectDigest:expected.digest,metadataOnly:true};
}
