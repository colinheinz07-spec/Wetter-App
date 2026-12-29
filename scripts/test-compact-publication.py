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


# Exercise the exact compact selection function without network or GRIB dependencies.
import ast
from datetime import timedelta
from types import SimpleNamespace
class Clock(datetime):
    @classmethod
    def now(cls, tz):
        return fixed.astimezone(tz)
def choose(stamp, product, short, available, guard_limits=g['PRODUCTS']):
    global fixed
    fixed=datetime.fromisoformat(stamp)
    probes=[]
    def index(run, hour):
        probes.append(run.hour)
        if run.hour not in available:
            raise HTTPError('url',404,'missing',None,None)
        return ['core']
    source=ast.parse((ROOT/'ingest-ifs.py').read_text())
    fn=next(node for node in source.body if isinstance(node,ast.FunctionDef) and node.name=='choose_run')
    namespace=dict(dt=SimpleNamespace(datetime=Clock,timezone=timezone,timedelta=timedelta),
                   Path=Path,__file__=str(ROOT/'ingest-ifs.py'),
                   runpy=SimpleNamespace(run_path=lambda _: {'PRODUCTS':guard_limits}),
                   HOURS=[0,240],PRODUCT=product,index=index,
                   selected=lambda rows: [(None,(key,)) for key in rows],CORE={'core'})
    exec(compile(ast.Module(body=[fn],type_ignores=[]),'ingest-ifs.py','exec'),namespace)
    try: run=namespace['choose_run'](short)
    except RuntimeError: run=None
    return (None if run is None else run.hour),probes

assert choose('2026-12-22T19:03:56+00:00','ifs',False,{0})==(None,[12])
assert choose('2026-12-22T18:59:00+00:00','ifs',False,{0})==(0,[12,0])
assert choose('2026-12-22T19:03:56+00:00','ifs',False,{12})==(12,[12])
assert choose('2026-12-22T19:00:00+00:00','ifs',False,{0})==(0,[12,0])
assert choose('2026-12-22T23:04:00+00:00','ifs',True,{6})==(None,[18])
assert choose('2026-12-22T19:03:56+00:00','aifs',False,{0})==(0,[18,12,6,0])
print('PASS: IFS compact main/short cycle selection shares existing publication age ceilings')


# Real failure 26 Dec 20:17 UTC: compact IFS index exhausted same-origin
# retry after RemoteDisconnected. Keep each mirror's own GRIB offsets.
import http.client
original='https://data.ecmwf.int/forecasts/20261226/12z/ifs/0p25/oper/20261226120000-36h-oper-fc'
google=original.replace('https://data.ecmwf.int/forecasts/','https://storage.googleapis.com/ecmwf-open-data/')
aws=original.replace('https://data.ecmwf.int/forecasts/','https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com/')
def mirror_case(outcomes):
    pending=iter(outcomes); calls=[]
    def fetch(url):
        calls.append(url)
        result=next(pending)
        if isinstance(result,Exception):raise result
        return result
    return lambda: t['combined_ifs_index'](fetch,original,now=lambda:now),calls
record=b'{"param":"2t","_offset":123,"_length":456}\n'
r,calls=mirror_case([http.client.RemoteDisconnected(),record])
assert r()==[{'param':'2t','_offset':123,'_length':456,'_base':google}]
assert calls==[original+'.index',google+'.index']
r,calls=mirror_case([http.client.RemoteDisconnected(),HTTPError('url',404,'lag',None,None),record])
assert r()[0]['_base']==aws and calls==[original+'.index',google+'.index',aws+'.index']
r,calls=mirror_case([record])
assert r()[0]['_base']==original and len(calls)==1
limits=Message();limits['Retry-After']='60'
r,calls=mirror_case([HTTPError('url',404,'replication lag',None,None),record])
assert r()[0]['_base']==google and len(calls)==2
r,calls=mirror_case([HTTPError('url',404,'missing',None,None)]*3)
try:r()
except HTTPError as got:assert got.code==404
else:raise AssertionError('Missing cycle accepted')
assert len(calls)==3
for e in [HTTPError('url',429,'limit',None,None),
          HTTPError('url',403,'auth',None,None),HTTPError('url',503,'retry',limits,None)]:
    r,calls=mirror_case([e])
    try:r()
    except HTTPError as got:assert got is e
    else:raise AssertionError('Explicit provider limit bypassed')
    assert len(calls)==1
r,calls=mirror_case([http.client.RemoteDisconnected()]*3)
try:r()
except http.client.RemoteDisconnected:pass
else:raise AssertionError('Unbounded retry')
assert len(calls)==3
r,calls=mirror_case([b'not-json'])
try:r()
except json.JSONDecodeError:pass
else:raise AssertionError('Malformed index accepted')
assert len(calls)==1
print('PASS: IFS combined index mirror recovery, exact origin offsets, bounded transient fallback, no explicit rate-limit bypass, all origins absent fail closed')
# Verify the actual wrapper hook used by both compact and native ingest:
# combined IFS shares the paired index; unrelated AIFS remains unchanged.
from types import SimpleNamespace
fake_ns={'PRODUCT':'ifs','ec':object()}
exec("def get(*args): raise AssertionError('unpatched transport')\ndef index(run,hour): return ['ordinary']\ndef file_base(run,hour): return source\ndef sample(row,spec,run,hour): return ('ordinary-sample',row,spec,run,hour)",fake_ns)
fake_ns['source']=original
loader_globals=t['load_ingester'].__globals__
old_runpy,old_get=loader_globals['runpy'],loader_globals['get']
old_recovery=loader_globals['TemperatureRangeRecovery']
class StubRecovery:
    def sample(self,ordinary,row,spec,run,hour,base,ec):
        assert base==original and ec is fake_ns['ec']
        return ('recovery',ordinary(row,spec,run,hour))
try:
    loader_globals['runpy']=SimpleNamespace(run_path=lambda _: dict(fake_ns))
    loader_globals['get']=lambda url: record
    loader_globals['TemperatureRangeRecovery']=StubRecovery
    wrapped=t['load_ingester']()
    assert wrapped['index'] is fake_ns['index']
    assert wrapped['sample'] is fake_ns['sample']
    assert wrapped['sample']('row',('temp2',1,-273.15),None,36)==('recovery',('ordinary-sample','row',('temp2',1,-273.15),None,36))
    assert wrapped['index'](None,36)[0]['_base']==original
    fake_ns['PRODUCT']='aifs'
    assert wrapped['index'](None,36)==['ordinary']
    assert wrapped['sample']('row',('temp2',1,-273.15),None,36)==('ordinary-sample','row',('temp2',1,-273.15),None,36)
finally:
    loader_globals['runpy']=old_runpy
    loader_globals['get']=old_get
    loader_globals['TemperatureRangeRecovery']=old_recovery
print('PASS: actual loader switches only combined IFS; AIFS unchanged')
