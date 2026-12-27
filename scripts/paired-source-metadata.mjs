// Pure offline paired-index checks; no fetch/dispatch. Exact source paths
// from ingest-ifs.py/ecmwf-transport.py, ingest-native-maps.py, ingest-gfs.py.
import {createHash} from 'node:crypto';
const H=3600000,roots=['https://data.ecmwf.int/forecasts/','https://storage.googleapis.com/ecmwf-open-data/','https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com/'];
const noaa='https://noaa-gfs-bdp-pds.s3.amazonaws.com/';
const ecore=['2t','2d','msl','tcc','10u','10v','tp'],gcore=['TMP:2 m above ground','DPT:2 m above ground','PRMSL:mean sea level','UGRD:10 m above ground','VGRD:10 m above ground','TCDC:entire atmosphere','APCP:surface'];
const range=(last,step=1,start=0)=>Array.from({length:Math.floor((last-start)/step)+1},(_,i)=>start+i*step);
const stamp=run=>new Date(run).toISOString().slice(0,13).replace(/[-T]/g,'');
const sha=s=>createHash('sha256').update(s).digest('hex');
const invalid=reason=>({state:'invalid_index',reason});
function baseCheck(run,lead){if(!Number.isSafeInteger(run)||run<0||run%(6*H)||!Number.isInteger(lead)||lead<0||lead>384)throw Error('invalid model cycle/lead')}
export function ecmwfExpected(lane,resolution,lead){
 const {workflow,product,candidateRun:run}=lane||{};baseCheck(run,lead);
 const native=workflow==='native-maps.yml',regional=product?.endsWith('-de'),id=product?.replace(/-de$/,'');
 if(!native&&workflow!=='ifs-data.yml'||!['ifs','ifs-short','aifs','aifs-ens-control'].includes(id)||regional&&!native)throw Error('unsupported ECMWF lane');
 const ifs=id.startsWith('ifs'),short=id==='ifs-short';
 if(ifs&&(run%(12*H)===6*H)!==short||resolution!=='0.25'&&!(native&&ifs&&resolution==='0.1'))throw Error('wrong resolution/cycle');
 let hours;
 if(short&&regional){if(lead<90||lead>144||lead%3)throw Error('wrong short lead');hours=range(lead,3);}
 else if(short){if(lead!==90)throw Error('wrong short lead');hours=range(90,6);}
 else if(ifs&&regional){if(lead!==360)throw Error('wrong regional lead');hours=[...range(144,3),...range(360,6,150)];}
 else if(ifs){if(lead!==240)throw Error('wrong IFS lead');hours=range(240,6);}
 else {if(lead!==360)throw Error('wrong AI lead');hours=range(360,6);}
 const st=stamp(run),model=ifs?'ifs':id==='aifs'?'aifs-single':'aifs-ens',stream=id==='aifs-ens-control'?'enfo':'oper',type=id==='aifs-ens-control'?'cf':'fc';
 const entries=hours.flatMap(h=>(resolution==='0.1'?['sfc','pl']:['combined']).map(part=>({provider:'ECMWF',run,lead:h,part,stream,type,path:st.slice(0,8)+'/'+st.slice(8)+'z/'+model+'/'+(resolution==='0.1'?'0p1':'0p25')+'/'+stream+'/'+st+'0000-'+h+'h-'+stream+'-'+type+(part==='combined'?'':'-'+part)})));
 return {entries,objects:entries.length*2,metadataOnly:true};
}
export function gfsExpected(lane,lead){
 const {workflow,product,candidateRun:run}=lane||{};baseCheck(run,lead);
 if(!['gfs-data.yml','native-maps.yml'].includes(workflow)||!['gfs','gfs-de'].includes(product)||product==='gfs-de'&&workflow!=='native-maps.yml')throw Error('unsupported GFS lane');
 const regional=product==='gfs-de';if(lead!==(regional?384:240))throw Error('wrong GFS lead');
 const st=stamp(run),hours=regional?[...range(120),...range(384,3,123)]:range(240,6);
 const entries=hours.map(h=>({provider:'NOAA',run,lead:h,path:'gfs.'+st.slice(0,8)+'/'+st.slice(8)+'/atmos/gfs.t'+st.slice(8)+'z.pgrb2.0p25.f'+String(h).padStart(3,'0')}));
 return {entries,objects:entries.length*2,metadataOnly:true};
}
export function indexAndObject(entry,origin){
 const valid=entry?.provider==='ECMWF'?roots.includes(origin):entry?.provider==='NOAA'?origin===noaa:false;
 if(!valid)throw Error('unsupported source origin');
 const data=origin+entry.path+(entry.provider==='ECMWF'?'.grib2':'');
 return {index:origin+entry.path+(entry.provider==='ECMWF'?'.index':'.idx'),data};
}
export function ecmwfIndex(entry,origin,{requestedUrl,finalUrl,body,dataUrl,dataSize,indexSize}={}){
 let pair;try{pair=indexAndObject(entry,origin)}catch{return invalid('origin')};
 if(entry.provider!=='ECMWF'||requestedUrl!==pair.index||finalUrl!==pair.index||dataUrl!==pair.data)return invalid('identity');
 if(typeof body!=='string'||!body.endsWith('\n')||Buffer.byteLength(body)>2097152||indexSize!==undefined&&(!Number.isSafeInteger(indexSize)||indexSize!==Buffer.byteLength(body)))return invalid('truncated_or_size');
 const rows=[],seen=new Set(),params=new Set();let offset=0;
 for(const line of body.trim().split(/\r?\n/)){
  let r;try{r=JSON.parse(line)}catch{return invalid('syntax')};
  const st=stamp(entry.run);
  if(r.date!==st.slice(0,8)||r.time!==st.slice(8)+'00'||String(r.step)!==String(entry.lead)||r.type!==entry.type||r.stream!==entry.stream||typeof r.param!=='string'||typeof r.levtype!=='string')return invalid('row_identity');
  if(entry.part==='pl'&&r.levtype!=='pl'||entry.part==='sfc'&&r.levtype==='pl')return invalid('wrong_part');
  if(!Number.isSafeInteger(r._offset)||r._offset!==offset||!Number.isSafeInteger(r._length)||r._length<=0||!Number.isSafeInteger(offset+r._length))return invalid('byte_ranges');
  const key=[r.levtype,r.param,r.levelist??'',r.number??''].join('|');if(seen.has(key))return invalid('duplicate_field');
  seen.add(key);offset+=r._length;rows.push(r);if(r.levtype==='sfc')params.add(r.param);
 }
 if(!rows.length||entry.part!=='pl'&&!ecore.filter(x=>entry.lead>0||x!=='tp').every(x=>params.has(x)))return invalid('missing_core');
 if(dataSize!==undefined&&(!Number.isSafeInteger(dataSize)||dataSize!==offset))return invalid('object_size');
 return {state:'parsed_index',entry,origin,rows:rows.length,sha256:sha(body),endOffset:offset,objectSizeConfirmed:dataSize!==undefined,transportSizeConfirmed:indexSize!==undefined,metadataOnly:true};
}
export function gfsIndex(entry,origin,{requestedUrl,finalUrl,body,dataUrl,dataSize,indexSize}={}){
 let pair;try{pair=indexAndObject(entry,origin)}catch{return invalid('origin')};
 if(entry.provider!=='NOAA'||requestedUrl!==pair.index||finalUrl!==pair.index||dataUrl!==pair.data)return invalid('identity');
 if(typeof body!=='string'||!body.endsWith('\n')||Buffer.byteLength(body)>2097152||indexSize!==undefined&&(!Number.isSafeInteger(indexSize)||indexSize!==Buffer.byteLength(body)))return invalid('truncated_or_size');
 let prev=-1,rows=0;const fields=new Set(),keys=new Set();
 for(const line of body.trim().split(/\r?\n/)){
  const m=/^(\d+):(\d+):d=(\d{10}):([^:]+):([^:]+):([^:]+):/.exec(line);
  if(!m||m[3]!==stamp(entry.run)||Number(m[1])!==rows+1||!Number.isSafeInteger(Number(m[2]))||Number(m[2])<=prev||(!rows&&Number(m[2])!==0))return invalid('row_or_range');
  const key=m.slice(4,7).join(':');if(keys.has(key))return invalid('duplicate_field');keys.add(key);
  prev=Number(m[2]);rows++;
  // Avoid accepting a near-name (APTMP/DSWRF), another lead, or just
  // a day-average of an instantaneous variable. APCP can have multiple
  // legitimate windows; +0 analysis is an explicit producer exception.
  const field=m[4]+':'+m[5],desc=m[6];
  if(entry.lead===0&&desc==='anl'||desc===entry.lead+' hour fcst'||field==='APCP:surface'&&new RegExp('^\\d+-'+entry.lead+' hour acc fcst$').test(desc))fields.add(field);
 }
 if(!rows||!gcore.filter(x=>entry.lead>0||x!=='APCP:surface').every(x=>fields.has(x)))return invalid('missing_core');
 if(dataSize!==undefined&&(!Number.isSafeInteger(dataSize)||dataSize<=prev))return invalid('object_size');
 return {state:'parsed_index',entry,origin,rows,sha256:sha(body),lastOffset:prev,objectSizeConfirmed:dataSize!==undefined,transportSizeConfirmed:indexSize!==undefined,metadataOnly:true};
}
export function pairedIndexCoverage(expected,parsed){
 if(!expected||!Array.isArray(parsed)||parsed.some(x=>x?.state!=='parsed_index'||!x.objectSizeConfirmed||!x.transportSizeConfirmed))return {state:'unproven_object_inventory'};
 const byPath=new Map();for(const p of parsed){if(byPath.has(p.entry.path))return {state:'invalid_metadata'};byPath.set(p.entry.path,p)}
 if([...byPath.keys()].some(path=>!expected.entries.some(e=>e.path===path)))return {state:'invalid_metadata'};
 // Paired data/index always same origin, pressure + surface may each use
 // a different official origin as the unchanged existing importer permits.
 const missing=expected.entries.filter(e=>!byPath.has(e.path)).map(e=>e.path);
 return {state:missing.length?'pending_metadata_inventory':'complete_metadata_inventory',objects:expected.objects,present:2*byPath.size,missing,metadataOnly:true};
}
