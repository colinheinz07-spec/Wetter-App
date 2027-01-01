// GitHub schedule remains a backstop, not a proof of publication. A recent
// successful/active workflow_dispatch already runs the same source check.
// Unknown history must never turn off the backstop. Ordinary dispatches and
// main pushes are not skipped; the producer itself guards observation times.
import {appendFileSync} from 'node:fs';
import {pathToFileURL} from 'node:url';
const WINDOW=5*60_000,active=new Set(['queued','in_progress','waiting','pending','requested']);
export function shouldSkipScheduledCheck({runs,now,currentRunId}){
 if(!Array.isArray(runs)||!Number.isSafeInteger(now)||!Number.isSafeInteger(currentRunId))return false;
 if(runs.some(r=>!Number.isSafeInteger(r?.id)||typeof r.event!=='string'||(!active.has(r.status)&&r.status!=='completed')||!Number.isFinite(Date.parse(r.created_at))||Date.parse(r.created_at)>now))return false;
 return runs.some(r=>{
  if(r.id===currentRunId||r.event!=='workflow_dispatch')return false;
  const created=Date.parse(r.created_at),started=Date.parse(r.run_started_at??r.created_at),age=now-created;
  if(age<0||age>=WINDOW||!Number.isFinite(started)||started>now)return false;
  return active.has(r.status)||r.status==='completed'&&r.conclusion==='success'&&now-started<WINDOW;
 });
}
export async function scheduleGuard({event,repo,token,runId,now=Date.now(),read=fetch}){
 if(event!=='schedule'||repo!=='colinheinz07-spec/Wetter-App'||!token||!Number.isSafeInteger(runId))return {skip:false,reason:'not_scheduled_or_configuration_unknown'};
 try{
  const r=await read('https://api.github.com/repos/'+repo+'/actions/workflows/live-imagery.yml/runs?branch=main&event=workflow_dispatch&per_page=10',{headers:{Authorization:'Bearer '+token,Accept:'application/vnd.github+json','User-Agent':'WetterNah-imagery-schedule-guard'},signal:AbortSignal.timeout(8000),cache:'no-store'});
  if(!r.ok||r.headers?.get?.('Retry-After'))return {skip:false,reason:'history_unavailable'};
  const data=await r.json();const skip=shouldSkipScheduledCheck({runs:data.workflow_runs,now,currentRunId:runId});return {skip,reason:skip?'recent_dispatcher_source_check':'backstop_source_check'};
 }catch{return {skip:false,reason:'history_unavailable'};}
}
async function main(){
 const result=await scheduleGuard({event:process.env.GITHUB_EVENT_NAME,repo:process.env.GITHUB_REPOSITORY,token:process.env.GH_TOKEN,runId:Number(process.env.GITHUB_RUN_ID)});
 console.log(JSON.stringify({kind:'imagery-schedule-guard',...result}));
 appendFileSync(process.env.GITHUB_OUTPUT,'skip='+result.skip+'\n');
}
if(process.argv[1]&&pathToFileURL(process.argv[1]).href===import.meta.url)await main();
