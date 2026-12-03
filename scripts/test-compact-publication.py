"""Regression cases for compact model freshness, a stale re-run and byte-range transport."""
from datetime import datetime, timezone
from email.message import Message
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
from urllib.error import HTTPError

ROOT=Path(__file__).parent
GUARD=ROOT/'compact-publication-guard.py'
g=runpy.run_path(str(GUARD))
t=runpy.run_path(str(ROOT/'ecmwf-transport.py'))
now=datetime.fromisoformat('2026-12-03T05:10:00+00:00')
def model(stamp, hours=240, name='GFS'):
    return {'model':name,'run':f'{stamp}:00:00+00:00','generated':f'{stamp}:30:00+00:00','maxHour':hours}

old=model('2026-12-02T18')
new=model('2026-12-03T00')
decision=g['decision']
assert decision(old,new,'gfs',now)=='publish'
assert decision(new,new,'gfs',now)=='unchanged'
for prior,candidate in [(new,old),(old,model('2026-12-02T18',239)),(old,model('2026-12-02T12')),
                        (old,model('2026-12-03T06')),(old,model('2026-12-03T00',name='IFS'))]:
    try:decision(prior,candidate,'gfs',now)
    except ValueError:pass
    else:raise AssertionError(f'Bad publication accepted: {candidate}')

with tempfile.TemporaryDirectory() as work:
    def git(*args):
        return subprocess.check_output(['git','-C',work,*args],text=True).strip()
    git('init','-q','-b','main')
    git('config','user.name','fixture')
    git('config','user.email','fixture@invalid.test')
    data=Path(work,'data');data.mkdir()
    target=data/'gfs.meta.json'
    target.write_text(json.dumps(old));git('add','.');git('commit','-qm','old workflow event SHA')
    git('branch','old-job')
    actual_now=datetime.now(timezone.utc)
    current=actual_now.replace(minute=0,second=0,microsecond=0)
    live={'model':'GFS','run':current.isoformat(),'generated':actual_now.isoformat(),'maxHour':240}
    target.write_text(json.dumps(live));git('commit','-qam','latest forecast baseline')
    git('switch','--quiet','old-job')
    target.write_text(json.dumps(live))
    call=[sys.executable,str(GUARD),'gfs']
    assert subprocess.check_output(call,cwd=work,text=True).strip()=='publish'
    git('restore','data/gfs.meta.json');git('switch','--quiet','main')
    assert subprocess.check_output(call,cwd=work,text=True).strip()=='unchanged'

class Reply:
    def __init__(self,status,extent,body):
        self.status=status;self.headers={'Content-Range':extent};self.body=body
    def read(self):return self.body
    def __enter__(self):return self
    def __exit__(self,*_):return False

def exercise(outcomes):
    pending=iter(outcomes);delays=[];requests=[]
    def mock(request,timeout):
        assert timeout==90
        requests.append(request.get_header('Range'))
        v=next(pending)
        if isinstance(v,Exception):raise v
        return v
    def fetch():
        return t['get']('https://example.test/record',20,8,open_url=mock, wait=delays.append,now=lambda:now)
    return fetch,requests,delays

reply=Reply(206,'bytes 20-27/200',b'abcdefgh')
run,requests,delays=exercise([ConnectionResetError(),Reply(206,'bytes 20-27/200',b'abc'),reply])
assert run()==b'abcdefgh' and delays==[1,3] and requests==['bytes=20-27']*3
head=Message();head['Retry-After']='5'
run,requests,delays=exercise([HTTPError('url',429,'limit',head,None),reply])
assert run()==b'abcdefgh' and delays==[5]
for error in [HTTPError('url',404,'missing',None,None),Reply(206,'bytes 21-28/200',b'abcdefgh'),Reply(200,'bytes 20-27/200',b'abcdefgh')]:
    run,requests,delays=exercise([error])
    try:run()
    except (HTTPError,ValueError):pass
    else:raise AssertionError('Invalid response accepted')
    assert len(requests)==1 and delays==[]
print('PASS: new/current/stale/regressing horizons, real Git current-main baseline, ECMWF retry and strict ranges')
