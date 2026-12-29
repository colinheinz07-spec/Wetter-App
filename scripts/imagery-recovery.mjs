// Additional recovery on the existing hourly Data coordinator, not a 5-minute scheduler.
// This lane reads only a published compact manifest; the existing importer alone
// checks source readiness and downloads verified imagery. No fabricated freshness.
export const IMAGERY_WORKFLOW='live-imagery.yml';
const MIN=60_000, maxAge={reflectivity:20*MIN,satellite:45*MIN},sha256=/^[0-9a-f]{64}$/;
const active=new Set(['queued','in_progress','waiting','pending','requested']);
export function imageryPublicationState(data,now){
 if(!Number.isFinite(now)||!data||data.schema!==1||!sha256.test(data.payloadSha256)||!data.products||typeof data.products!=='object'||Array.isArray(data.products))return {state:'invalid'};
 const times={},due=[];
 for(const [key,limit] of Object.entries(maxAge)){
  const item=data.products[key];
  if(!item){due.push(key);continue;}
  const time=Date.parse(item.time);
  if(!Number.isFinite(time)||time>now||!sha256.test(item.pngSha256)||!Number.isSafeInteger(item.pngBytes)||item.pngBytes<=0)return {state:'invalid'};
  times[key]=item.time;
  if(now-time>=limit)due.push(key);
 }
 return {state:due.length?'behind':'current',times,due};
}
export async function recoverImagery({slot,now,read,activeRuns,recentRuns,dispatch,log=()=>{}}){
 const emit=(result)=>{log({kind:'imagery-control',workflow:IMAGERY_WORKFLOW,...result});return result;};
 if(!Number.isSafeInteger(slot)||!Number.isFinite(now)||now<slot||now-slot>=60*MIN)return emit({state:'outside_hour'});
 let result;
 try{
  const r=await read('main/data/live-imagery.meta.json',slot);
  if(r.status===404)result={state:'missing'};
  else if(r.ok)result=imageryPublicationState(await r.json(),now);
  else return emit({state:'publication_unknown',http:r.status});
 }catch{return emit({state:'publication_unknown'});}
 log({kind:'imagery-publication',...result});
 if(result.state==='current')return emit({state:'already_current'});
 // Corrupt/unknown metadata is not interpreted as a known valid observation.
 // A 404 or a verified stale/missing product may be checked by the importer.
 if(!['missing','behind'].includes(result.state))return emit({state:'publication_unknown'});
 try{
  const recent=await recentRuns(IMAGERY_WORKFLOW);
  if(!Array.isArray(recent)||recent.some(r=>!Number.isSafeInteger(r.id)||!Number.isFinite(Date.parse(r.created_at))||!(active.has(r.status)||r.status==='completed')))return emit({state:'unknown_history'});
  if(recent.some(r=>r.event!=='pull_request'&&(active.has(r.status)||now-Date.parse(r.created_at)<12*MIN)))return emit({state:'running_or_recent'});
  const running=await activeRuns(IMAGERY_WORKFLOW);
  if(!Array.isArray(running)||running.some(r=>!Number.isSafeInteger(r.id)||!active.has(r.status)))return emit({state:'unknown_history'});
  if(running.some(r=>r.event!=='pull_request'))return emit({state:'running'});
 }catch{return emit({state:'unknown_history'});}
 try{await dispatch(IMAGERY_WORKFLOW,{});return emit({state:'dispatched',publicationState:result.state,due:result.due||[]});}
 catch{return emit({state:'dispatch_failed'});}
}
