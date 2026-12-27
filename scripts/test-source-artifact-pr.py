"""One-off PR-only artifact transport test. Never called by coordinator.

Only this exact same-repo #48 synchronize event is allowed, and test objects
are namespaced and use an incompatible outer schema. No dispatch endpoint,
no deletion, no overwrite, no secrets written, no production artifact names.
"""
import datetime as dt, hashlib, io, json, os, re, sys, urllib.error, urllib.parse, urllib.request, zipfile
from pathlib import Path
REPO='colinheinz07-spec/Wetter-App'
REPO_ID=1458747417
WF_ID=456295270
BRANCH='dot/source-control-inventory-state-contract-20261227'
PRIOR=52152978039
PRIOR_SHA='20e74433f6bd32e0d4cdfa348b72247b27ff2bb6'
API='https://api.github.com/repos/'+REPO+'/actions/'
MAX_ARCHIVE=16384
TEST_NAMES={'intent':'wetternah-model-control-test-intent-v1','result':'wetternah-model-control-test-result-v1'}
SHA=re.compile(r'^[0-9a-f]{64}$')
class Refuse(Exception): pass
def check(ok,why):
    if not ok: raise Refuse(why)
def digest(b):return hashlib.sha256(b).hexdigest()
def normsha(v):
    h=v.removeprefix('sha256:') if isinstance(v,str) else ''
    check(bool(SHA.fullmatch(h)),'invalid digest')
    return h
def date(v):
    try:return dt.datetime.fromisoformat(v.replace('Z','+00:00'))
    except (ValueError,TypeError,AttributeError):raise Refuse('invalid timestamp') from None
def bounded(res,limit):
    data=res.read(limit+1);check(len(data)<=limit,'response exceeds cap');return data
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None
OPEN=urllib.request.build_opener(NoRedirect)
def api_headers(token):
    check(bool(token),'missing workflow token')
    return {'Authorization':'Bearer '+token,'Accept':'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28','User-Agent':'WetterNah-PR-artifact-test'}
def api_json(token,path):
    try:
        with OPEN.open(urllib.request.Request(API+path,headers=api_headers(token)),timeout=15) as res:
            check(res.status==200,'unexpected API status')
            return json.loads(bounded(res,131072))
    except urllib.error.HTTPError as e:raise Refuse('GitHub API HTTP '+str(e.code)) from None
    except (OSError,ValueError):raise Refuse('GitHub API unavailable or malformed') from None
def download_archive(token,artifact_id):
    check(type(artifact_id)is int and artifact_id>0,'invalid artifact ID')
    try:
        with OPEN.open(urllib.request.Request(API+'artifacts/'+str(artifact_id)+'/zip',headers=api_headers(token)),timeout=15) as res:
            check(res.status==200,'unexpected artifact response')
            return bounded(res,MAX_ARCHIVE)
    except urllib.error.HTTPError as e:
        check(e.code==302,'artifact download HTTP '+str(e.code))
        signed=e.headers.get('Location','')
    target=urllib.parse.urlsplit(signed)
    # Never carry Authorization to blob storage, or log a signed URL.
    check(target.scheme=='https' and target.port in (None,443) and target.username is None and target.password is None and target.hostname and target.hostname.endswith(('.blob.core.windows.net','.actions.githubusercontent.com','.githubusercontent.com')),'unrecognized artifact redirect origin')
    try:
        with OPEN.open(urllib.request.Request(signed,headers={'User-Agent':'WetterNah-PR-artifact-test'}),timeout=15) as res:
            check(res.status==200,'unexpected archive response')
            return bounded(res,MAX_ARCHIVE)
    except urllib.error.HTTPError as e:raise Refuse('archive HTTP '+str(e.code)) from None
    except OSError:raise Refuse('archive unavailable') from None
def validate_run(run,runid,head,*,prior=False):
    check(run.get('id')==runid and run.get('workflow_id')==WF_ID and run.get('event')=='pull_request' and run.get('head_branch')==BRANCH and run.get('head_sha')==head,'run identity mismatch')
    check(run.get('repository',{}).get('id')==REPO_ID and run.get('head_repository',{}).get('id')==REPO_ID,'run repository mismatch')
    if prior:check(run.get('status')=='completed' and run.get('conclusion')=='success','prior run not completed successfully')
    else:check(run.get('run_attempt')==1,'one attempt only')
def list_artifacts(token,runid):
    out=api_json(token,'runs/'+str(runid)+'/artifacts?per_page=100')
    a=out.get('artifacts')
    check(isinstance(a,list) and out.get('total_count')==len(a)<=100,'incomplete artifact list')
    return a
def unique_artifact(rows,name):
    matches=[x for x in rows if x.get('name')==name]
    check(len(matches)<=1,'duplicate artifact name')
    return matches[0] if matches else None
def validate_metadata(a,kind,runid,head,artifact_id,upload_digest,now):
    check(a and a.get('name')==TEST_NAMES[kind] and a.get('id')==artifact_id,'artifact identity mismatch')
    w=a.get('workflow_run',{})
    check(w.get('id')==runid and w.get('repository_id')==REPO_ID and w.get('head_repository_id')==REPO_ID and w.get('head_branch')==BRANCH and w.get('head_sha')==head,'artifact run identity mismatch')
    check(a.get('expired') is False and type(a.get('size_in_bytes'))is int and 0<a['size_in_bytes']<=MAX_ARCHIVE,'artifact expired or oversized')
    created,expires=date(a.get('created_at')),date(a.get('expires_at'))
    check(created.tzinfo and expires.tzinfo and created<=now+dt.timedelta(minutes=1) and now<expires and 23*3600<=(expires-created).total_seconds()<=25*3600,'artifact retention/expiry mismatch')
    check(normsha(a.get('digest'))==normsha(upload_digest),'server/upload digest mismatch')
def read_archive(blob,a,kind):
    check(len(blob)==a['size_in_bytes'] and digest(blob)==normsha(a.get('digest')),'archive bytes/digest mismatch')
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            infos=z.infolist()
            check(len(infos)==1,'archive must contain exactly one member')
            i=infos[0]
            check(i.filename==kind+'.json' and not i.is_dir() and not (i.flag_bits & 1) and (i.external_attr>>16 & 0o170000) in (0,0o100000) and i.file_size<=1024 and i.compress_size<=MAX_ARCHIVE,'invalid archive member')
            data=z.read(i);check(len(data)==i.file_size and len(data)<=1024,'payload too large')
            return data
    except (zipfile.BadZipFile,RuntimeError,NotImplementedError,ValueError):raise Refuse('invalid zip archive') from None
def payload(data,kind,runid,head):
    try:v=json.loads(data)
    except ValueError:raise Refuse('invalid payload JSON') from None
    check(isinstance(v,dict) and set(v)=={'schema','testOnly','kind','runId','head','state'} and v['schema']=='wetternah-transport-proof-v1' and v['testOnly'] is True and v['kind']==kind and v['runId']==runid and v['head']==head and isinstance(v['state'],dict),'payload schema/identity')
    check(v['state'].get('runId')==runid and v['state'].get('schema')==1,'embedded synthetic state mismatch')
    return v
def context():
    check(os.environ.get('GITHUB_REPOSITORY')==REPO and os.environ.get('GITHUB_EVENT_NAME')=='pull_request' and os.environ.get('GITHUB_RUN_ATTEMPT')=='1','not authorized PR test context')
    with open(os.environ['GITHUB_EVENT_PATH']) as f:event=json.load(f)
    pr=event.get('pull_request',{})
    check(event.get('action')=='synchronize' and event.get('before')==PRIOR_SHA and pr.get('number',event.get('number'))==48 and pr.get('head',{}).get('ref')==BRANCH,'not the single approved synchronization')
    head=pr['head']['sha']
    check(pr['head'].get('repo',{}).get('id')==REPO_ID and re.fullmatch(r'[0-9a-f]{40}',head),'wrong PR identity')
    return int(os.environ['GITHUB_RUN_ID']),head,Path(os.environ['RUNNER_TEMP'])/'wetternah-artifact-proof'

def offline():
    now=dt.datetime(2026,12,27,18,0,tzinfo=dt.timezone.utc)
    runid=42; head='1'*40
    run={'id':runid,'workflow_id':WF_ID,'event':'pull_request','head_branch':BRANCH,'head_sha':head,'repository':{'id':REPO_ID},'head_repository':{'id':REPO_ID},'run_attempt':1}
    def refuses(fn):
        try:fn()
        except Refuse:return
        raise AssertionError('unsafe condition accepted')
    validate_run(run,runid,head)
    refuses(lambda:validate_run({**run,'head_sha':'2'*40},runid,head))
    refuses(lambda:validate_run({**run,'event':'workflow_dispatch'},runid,head))
    refuses(lambda:validate_run({**run,'head_repository':{'id':1}},runid,head))
    v={'schema':'wetternah-transport-proof-v1','testOnly':True,'kind':'intent','runId':runid,'head':head,'state':{'schema':1,'runId':runid}}
    data=json.dumps(v).encode()
    def zipped(members):
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,'w',compression=zipfile.ZIP_DEFLATED) as z:
            for name,b in members:z.writestr(name,b)
        return buf.getvalue()
    blob=zipped([('intent.json',data)])
    a={'id':7,'name':TEST_NAMES['intent'],'workflow_run':{'id':runid,'repository_id':REPO_ID,'head_repository_id':REPO_ID,'head_branch':BRANCH,'head_sha':head},'expired':False,'size_in_bytes':len(blob),'created_at':now.isoformat(),'expires_at':(now+dt.timedelta(days=1)).isoformat(),'digest':'sha256:'+digest(blob)}
    validate_metadata(a,'intent',runid,head,7,digest(blob),now)
    for bad in [{**a,'expired':True},{**a,'expires_at':now.isoformat()},{**a,'expires_at':(now+dt.timedelta(days=2)).isoformat()},{**a,'digest':'sha256:'+'1'*64},{**a,'workflow_run':{**a['workflow_run'],'id':43}},{**a,'size_in_bytes':MAX_ARCHIVE+1}]:
        refuses(lambda:validate_metadata(bad,'intent',runid,head,7,digest(blob),now))
    assert unique_artifact([],TEST_NAMES['intent']) is None
    refuses(lambda:unique_artifact([a,a],TEST_NAMES['intent']))
    assert payload(read_archive(blob,a,'intent'),'intent',runid,head)==v
    refuses(lambda:read_archive(blob+b'X',a,'intent'))
    refuses(lambda:payload(data,'intent',runid+1,head))
    refuses(lambda:payload(json.dumps({**v,'schema':1}).encode(),'intent',runid,head))
    for member in [[('../intent.json',data)],[('intent.json',data),('extra.json',b'x')],[('intent.json',b'x'*1025)]]:
        b=zipped(member);bad={**a,'size_in_bytes':len(b),'digest':'sha256:'+digest(b)}
        refuses(lambda:read_archive(b,bad,'intent'))
    print('PASS offline identity, expiration, archive hash/size/member/schema, duplicate and absent artifact tests')


PRIOR_PROOF_RUN=52153691199
PRIOR_PROOF_SHA='ae4ef35bcfa4773c6487aa0019d2cac1b105bb51'
PRIOR_PROOF={
 'intent':(17994155108,523,613,'14aa1f7fbecf350c557a0366b53c4665ac76733331e95cee0a0113d4c2e7a0e9','2026-12-28T18:39:17Z'),
 'result':(17994135119,531,628,'4cfcdd7b5592c96b55710079df63f49faa7cbe674d95f362380db47b3f99d8ee','2026-12-28T18:39:18Z'),
}
def prior_download():
    # Separate approved one-off follow-up in the naturally triggered PR
    # verify job. Only the two known prior test artifacts may be downloaded.
    # No upload, overwrite, deletion, or unrelated artifact download.
    check(os.environ.get('GITHUB_REPOSITORY')==REPO and os.environ.get('GITHUB_EVENT_NAME')=='pull_request' and os.environ.get('GITHUB_RUN_ATTEMPT')=='1','not authorized PR test context')
    with open(os.environ['GITHUB_EVENT_PATH']) as f:event=json.load(f)
    pr=event.get('pull_request',{})
    check(event.get('action')=='synchronize' and event.get('before')==PRIOR_PROOF_SHA and event.get('number')==48 and pr.get('head',{}).get('ref')==BRANCH and pr.get('head',{}).get('repo',{}).get('id')==REPO_ID,'not the single approved prior-download synchronization')
    token=os.environ.get('GH_TOKEN','');runid=int(os.environ['GITHUB_RUN_ID']);head=pr['head']['sha']
    validate_run(api_json(token,'runs/'+str(runid)),runid,head)
    validate_run(api_json(token,'runs/'+str(PRIOR_PROOF_RUN)),PRIOR_PROOF_RUN,PRIOR_PROOF_SHA,prior=True)
    check(not list_artifacts(token,runid),'current prior-download run must not upload artifacts')
    rows=list_artifacts(token,PRIOR_PROOF_RUN);check(len(rows)==2,'prior test has unexpected artifact set')
    now=dt.datetime.now(dt.timezone.utc);total=0
    for kind,(aid,archive_bytes,payload_bytes,sha,expiry) in PRIOR_PROOF.items():
        a=unique_artifact(rows,TEST_NAMES[kind]);validate_metadata(a,kind,PRIOR_PROOF_RUN,PRIOR_PROOF_SHA,aid,sha,now)
        check(a['size_in_bytes']==archive_bytes and a['expires_at']==expiry,'prior artifact fixed metadata changed')
        # Digest/length identity means this is exactly the same synthetic
        # body that already passed model-source-control-contract replay.
        data=read_archive(download_archive(token,aid),a,kind);payload(data,kind,PRIOR_PROOF_RUN,PRIOR_PROOF_SHA)
        check(len(data)==payload_bytes,'prior payload length changed')
        total+=len(data)
        print('PR-only prior archive verified id',aid,'prior run',PRIOR_PROOF_RUN,'current run',runid,'archive bytes',archive_bytes,'payload bytes',len(data),'SHA256',sha,'expires',expiry)
    check(total==1241,'prior payload aggregate changed')
    check(not list_artifacts(token,runid),'prior-download run created artifacts')
    print('PASS actual earlier same-repo workflow archive download, exact original test-only schema; no upload, no production transport')

def main(mode):
    if mode=='offline':offline();return
    if mode=='prior-download':prior_download();return
    runid,head,folder=context();token=os.environ.get('GH_TOKEN','')
    validate_run(api_json(token,'runs/'+str(runid)),runid,head)
    if mode=='preflight':
        prior=api_json(token,'runs/'+str(PRIOR));validate_run(prior,PRIOR,PRIOR_SHA,prior=True)
        a=list_artifacts(token,PRIOR)
        check(not a,'unexpected previous artifact, do not upload')
        check(not list_artifacts(token,runid),'current run already has artifacts')
        print('PR-only authenticated prior-run metadata HTTP 200: exact run',PRIOR,'artifacts=0; prior state unavailable; no prior download claimed')
        return
    check(mode=='verify','unknown command')
    rows=list_artifacts(token,runid);check(len(rows)==2,'expected exactly two test artifacts')
    now=dt.datetime.now(dt.timezone.utc);total=0
    for kind in TEST_NAMES:
        a=unique_artifact(rows,TEST_NAMES[kind]);aid=int(os.environ[kind.upper()+'_ARTIFACT_ID'])
        validate_metadata(a,kind,runid,head,aid,os.environ[kind.upper()+'_ARTIFACT_DIGEST'],now)
        data=read_archive(download_archive(token,aid),a,kind);payload(data,kind,runid,head)
        check(data==(folder/(kind+'.json')).read_bytes(),'uploaded original differs')
        (folder/('downloaded-'+kind+'.json')).write_bytes(data)
        total+=a['size_in_bytes']
        print('PR-only verified',kind,'id',aid,'archive bytes',a['size_in_bytes'],'payload bytes',len(data),'digest',a['digest'],'created',a['created_at'],'expires',a['expires_at'],'run',runid)
    check(total<=32768,'total archive cap')
    print('PASS two exact authenticated archives; sum bytes',total,'no production transport')
if __name__=='__main__':
    try:main(sys.argv[1])
    except Refuse as e:sys.exit('FAIL closed: '+str(e))
