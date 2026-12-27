"""Draft-only source audit checkpoint transport. No producer or dispatch call.

Reuse audited same-repo read-only ZIP redirect/API helpers from the prior PR
proof. The audit artifact is a distinct schema/name, never a control state.
"""
import datetime as dt, json, os, re, runpy, sys, io, zipfile
from pathlib import Path
helper=runpy.run_path(str(Path(__file__).with_name('test-source-artifact-pr.py')))
check=helper['check'];Refuse=helper['Refuse'];api_json=helper['api_json'];list_artifacts=helper['list_artifacts'];download_archive=helper['download_archive'];digest=helper['digest'];normsha=helper['normsha'];date=helper['date']
REPO='colinheinz07-spec/Wetter-App'
REPO_ID=1458747417
WF_ID=456295270
BRANCH='dot/source-control-inventory-state-contract-20261227'
SCHEMA='wetternah-source-audit-v1'
SCOPE='read_only_no_reservation_authority'
T=300_000
MAX=12_288
MAX_ARCHIVE=16_384
def now_ms():return int(dt.datetime.now(dt.timezone.utc).timestamp()*1000)
def slot_iso(t):return dt.datetime.fromtimestamp(t/1000,dt.timezone.utc).isoformat(timespec='milliseconds').replace('+00:00','Z')
def context():
    check(os.environ.get('GITHUB_REPOSITORY')==REPO and os.environ.get('GITHUB_EVENT_NAME')=='workflow_dispatch' and os.environ.get('GITHUB_REF')=='refs/heads/'+BRANCH and os.environ.get('GITHUB_WORKFLOW_REF')==REPO+'/.github/workflows/model-hourly.yml@refs/heads/'+BRANCH and os.environ.get('GITHUB_RUN_ATTEMPT')=='1' and os.environ.get('MODEL_MODE')=='source_audit','not exact draft audit event')
    with open(os.environ['GITHUB_EVENT_PATH']) as f:event=json.load(f)
    inputs=event.get('inputs',{})
    raw=os.environ.get('MODEL_SLOT_UTC','');seq=os.environ.get('AUDIT_SEQUENCE','');p=os.environ.get('AUDIT_PRIOR_RUN_ID','')
    check(inputs.get('mode')=='source_audit' and inputs.get('slot_utc')==raw and str(inputs.get('audit_sequence'))==seq and str(inputs.get('audit_prior_run_id',''))==p,'audit inputs mismatch')
    check(re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:00\.000Z',raw) and seq in ('1','2','3'),'invalid audit slot or sequence')
    slot=int(date(raw).timestamp()*1000);now=now_ms();head=os.environ.get('GITHUB_SHA','');run=int(os.environ['GITHUB_RUN_ID'])
    check(slot%T==0 and 0<=now-slot<T and date(raw).minute==int(seq)*5 and re.fullmatch(r'[0-9a-f]{40}',head) and run>0,'expired/unsafe audit slot')
    check((seq=='1' and p=='') or (seq!='1' and re.fullmatch(r'[1-9]\d{0,15}',p) and int(p)!=run),'invalid prior audit input')
    return slot,int(seq),int(p) if p else None,run,head,Path(os.environ['RUNNER_TEMP'])/'wetternah-source-audit'
def audit_name(seq,run):return f'{SCHEMA}-{seq}-{run}'
def verify_run(r,run,head,slot,*,prior):
    check(r.get('id')==run and r.get('workflow_id')==WF_ID and r.get('event')=='workflow_dispatch' and r.get('head_branch')==BRANCH and r.get('head_sha')==head and r.get('run_attempt')==1 and r.get('display_title')=='WetterNah model control source_audit '+slot_iso(slot),'audit workflow identity mismatch')
    check(r.get('repository',{}).get('id')==REPO_ID and r.get('head_repository',{}).get('id')==REPO_ID,'audit repository mismatch')
    started=int(date(r.get('run_started_at')).timestamp()*1000)
    check(slot<=started<slot+T,'audit workflow started outside its slot')
    if prior:
        check(r.get('status')=='completed' and r.get('conclusion')=='success','prior audit not terminal successful')
        finished=int(date(r.get('updated_at')).timestamp()*1000)
        check(started<=finished<slot+T,'prior audit finished outside its slot')
    else:check(r.get('status')=='in_progress','current audit not in progress')
def verify_metadata(rows,run,head,seq,slot,now):
    check(len(rows)==1,'prior audit must contain exactly one checkpoint')
    a=rows[0];w=a.get('workflow_run',{})
    check(a.get('name')==audit_name(seq,run) and type(a.get('id'))is int and a['id']>0 and w.get('id')==run and w.get('repository_id')==REPO_ID and w.get('head_repository_id')==REPO_ID and w.get('head_branch')==BRANCH and w.get('head_sha')==head,'prior audit artifact identity mismatch')
    check(a.get('expired') is False and type(a.get('size_in_bytes'))is int and 0<a['size_in_bytes']<=MAX_ARCHIVE,'expired or oversized audit artifact')
    created,expires=date(a.get('created_at')),date(a.get('expires_at'))
    check(created.tzinfo and expires.tzinfo and created<=now<expires and slot<=int(created.timestamp()*1000)<slot+T and 23*3600<=(expires-created).total_seconds()<=25*3600,'audit artifact creation/expiry mismatch')
    normsha(a.get('digest'))
    return a
def read_checkpoint(blob,a,run,head,seq,slot):
    check(len(blob)==a['size_in_bytes'] and digest(blob)==normsha(a.get('digest')),'audit archive bytes/digest mismatch')
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            infos=z.infolist();check(len(infos)==1,'audit archive member count')
            i=infos[0]
            check(i.filename=='checkpoint.json' and not i.is_dir() and not (i.flag_bits & 1) and (i.external_attr>>16 & 0o170000) in (0,0o100000) and i.file_size<=MAX and i.compress_size<=MAX_ARCHIVE,'unsafe audit archive member')
            raw=z.read(i);check(len(raw)==i.file_size and 0<len(raw)<=MAX,'audit payload cap')
    except (zipfile.BadZipFile,RuntimeError,NotImplementedError,ValueError):raise Refuse('invalid audit ZIP') from None
    try:v=json.loads(raw);body=raw.decode('utf-8')
    except (ValueError,UnicodeError):raise Refuse('invalid audit JSON') from None
    check(isinstance(v,dict) and set(v)=={'schema','scope','reservationAuthority','runId','head','slot','sequence','createdAt','cooldown','progress'} and v['schema']==SCHEMA and v['scope']==SCOPE and v['reservationAuthority'] is False and v['runId']==run and v['head']==head and v['slot']==slot and v['sequence']==seq and type(v['createdAt'])is int and slot<=v['createdAt']<slot+T,'audit payload identity/schema mismatch')
    return body
def main():
    slot,seq,prior,run,head,folder=context();token=os.environ.get('GH_TOKEN','')
    verify_run(api_json(token,'runs/'+str(run)),run,head,slot,prior=False)
    check(not list_artifacts(token,run),'current audit already has artifacts')
    folder.mkdir(exist_ok=False)
    if prior is None:
        print('audit bootstrap explicit; no prior checkpoint, no control authority; API read calls=2')
        return
    verify_run(api_json(token,'runs/'+str(prior)),prior,head,slot-T,prior=True)
    a=verify_metadata(list_artifacts(token,prior),prior,head,seq-1,slot-T,dt.datetime.now(dt.timezone.utc))
    body=read_checkpoint(download_archive(token,a['id']),a,prior,head,seq-1,slot-T)
    verified=now_ms();check(slot<=verified<slot+T,'audit expired during prior transport')
    env={'scope':'verified_audit_transport_only','priorRunId':prior,'artifactId':a['id'],'archiveDigest':normsha(a['digest']),'verifiedAt':verified,'body':body}
    with (folder/'prior.json').open('x') as out:json.dump(env,out,separators=(',',':'))
    print('audit-only earlier checkpoint verified; prior',prior,'artifact',a['id'],'archive bytes',a['size_in_bytes'],'payload bytes',len(body.encode()),'digest',a['digest'],'expires',a['expires_at'],'API reads=5 + at most 1 token-free signed archive GET; no control authority')

def offline():
    slot=1798398300000;run=101;head='a'*40
    now=dt.datetime.fromtimestamp((slot+1000)/1000,dt.timezone.utc)
    r={'id':run,'workflow_id':WF_ID,'event':'workflow_dispatch','head_branch':BRANCH,'head_sha':head,'run_attempt':1,'display_title':'WetterNah model control source_audit '+slot_iso(slot),'repository':{'id':REPO_ID},'head_repository':{'id':REPO_ID},'status':'completed','conclusion':'success','run_started_at':slot_iso(slot),'updated_at':slot_iso(slot+1000)}
    def bad(fn):
        try:fn()
        except Refuse:return
        raise AssertionError('unsafe audit transport accepted')
    verify_run(r,run,head,slot,prior=True)
    for x in [{'head_sha':'b'*40},{'display_title':'WetterNah model control hourly '+slot_iso(slot)},{'status':'queued'},{'run_attempt':2},{'head_branch':'main'},{'workflow_id':1},{'run_started_at':slot_iso(slot-T)},{'updated_at':slot_iso(slot+T)}]:bad(lambda:verify_run({**r,**x},run,head,slot,prior=True))
    v={'schema':SCHEMA,'scope':SCOPE,'reservationAuthority':False,'runId':run,'head':head,'slot':slot,'sequence':1,'createdAt':slot+1000,'cooldown':{'DWD':None,'ECMWF':None,'NOAA':None},'progress':[]}
    def zipped(data,filename='checkpoint.json'):
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,'w',compression=zipfile.ZIP_DEFLATED) as z:z.writestr(filename,data)
        return buf.getvalue()
    b=zipped(json.dumps(v).encode())
    a={'id':7,'name':audit_name(1,run),'workflow_run':{'id':run,'repository_id':REPO_ID,'head_repository_id':REPO_ID,'head_branch':BRANCH,'head_sha':head},'expired':False,'size_in_bytes':len(b),'created_at':now.isoformat(),'expires_at':(now+dt.timedelta(days=1)).isoformat(),'digest':'sha256:'+digest(b)}
    assert verify_metadata([a],run,head,1,slot,now)==a
    later=now+dt.timedelta(minutes=5)
    assert verify_metadata([a],run,head,1,slot,later)==a
    late={**a,'created_at':slot_iso(slot+T),'expires_at':slot_iso(slot+T+86400000)}
    bad(lambda:verify_metadata([late],run,head,1,slot,later))
    assert json.loads(read_checkpoint(b,a,run,head,1,slot))==v
    for rows in [[],[a,a],[{**a,'expired':True}],[{**a,'name':audit_name(2,run)}],[{**a,'expires_at':now.isoformat()}],[{**a,'workflow_run':{**a['workflow_run'],'id':999}}],[{**a,'created_at':slot_iso(slot-T)}]]:bad(lambda:verify_metadata(rows,run,head,1,slot,now))
    bad(lambda:read_checkpoint(b+b'x',a,run,head,1,slot))
    bad(lambda:read_checkpoint(b,a,run,head,2,slot))
    for payload in [{**v,'scope':'production'},{**v,'reservationAuthority':True},{**v,'createdAt':slot+T},{**v,'head':'b'*40}]:
        z=zipped(json.dumps(payload).encode());bad(lambda:read_checkpoint(z,{**a,'size_in_bytes':len(z),'digest':digest(z)},run,head,1,slot))
    z=zipped(json.dumps(v).encode(),'../checkpoint.json');bad(lambda:read_checkpoint(z,{**a,'size_in_bytes':len(z),'digest':digest(z)},run,head,1,slot))
    z=zipped(b'x'*(MAX+1));bad(lambda:read_checkpoint(z,{**a,'size_in_bytes':len(z),'digest':digest(z)},run,head,1,slot))
    print('PASS offline audit prior run/title/head/sequence/expiry/digest/archive/schema caps; no network')

if __name__=='__main__':
    try:
        if sys.argv[1:] == ['offline']:offline()
        elif sys.argv[1:] == ['guard']:
            slot,seq,prior,run,head,folder=context()
            age=now_ms()-slot
            check(0<=age<T,'audit slot expired during guard')
            print('audit slot guard OK; slot',slot_iso(slot),'age ms',age,'sequence',seq)
        else:main()
    except Refuse as e:sys.exit('FAIL closed audit transport: '+str(e))
