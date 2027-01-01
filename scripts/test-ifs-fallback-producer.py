"""Exercise exact main and selector using synthetic inventories; no network or publication."""
import argparse,ast,datetime as dt,sys,urllib.error,runpy,tempfile
from pathlib import Path
from types import SimpleNamespace
p=Path(__file__).with_name('ingest-native-maps.py');tree=ast.parse(p.read_text());selected={'IFSCyclePending','choose_ready_native_ifs','choose_ready_native_ifs_short','main'}
module=ast.Module(body=[n for n in tree.body if isinstance(n,(ast.ClassDef,ast.FunctionDef)) and n.name in selected],type_ignores=[])
now=dt.datetime(2026,12,22,19,tzinfo=dt.timezone.utc);cycle=now.replace(hour=12);short_cycle=now.replace(hour=18);old=cycle-dt.timedelta(hours=12)
class Clock(dt.datetime):
 @classmethod
 def now(cls,tz=None):return now
clock=SimpleNamespace(datetime=Clock,timezone=dt.timezone,timedelta=dt.timedelta)
class Writer:
 def __init__(self,path,model,run,hours,points,**kwargs):
  self.meta={'model':model,'run':run,'generated':now.isoformat(),'hours':hours,'frames':{}};self.points=SimpleNamespace(meta={}) if points else None;self.steps=[];self.snow_event_requests=[];writes.append(self)
 def enable_ifs_snow_event_points(self,source,step,hours):
  self.snow_event_requests.append((source,step,list(hours)))
 def add(self,g,h,data,scales):self.steps.append(h);self.meta['grid']=g;self.meta['frames'][str(h)]=list(data)
 def finish(self):pass

def run_case(regional,fallback,mode='ready',short=False,gust=False):
 global writes
 writes=[];reads=[]
 core={'temp2','wind'}
 def index(run,h):
  reads.append(('combined',run,h))
  if mode=='missing':raise urllib.error.HTTPError('url',404,'',None,None)
  if mode=='transport':raise urllib.error.HTTPError('url',503,'',None,None)
  if mode=='incomplete':return ['temp2']
  return list(core)
 def high(api,run,h):
  reads.append(('split',run,h));
  if mode=='missing':raise urllib.error.HTTPError('url',404,'',None,None)
  if mode=='transport':raise urllib.error.HTTPError('url',503,'',None,None)
  return ['temp2'] if mode=='incomplete' else list(core)
 space={'index':index,'gust':gust,'GUST_INTERVAL_PROOF':{}};exec('def frame(run,h):\n fields=index(run,h)\n if gust and h in (294,300,306):\n  GUST_INTERVAL_PROOF[h]=[h-6,h]\n  if h!=306:fields.append("gust")\n return None,fields',space)
 api=dict(frame=space['frame'],selected=lambda r:[(None,(k,)) for k in r],CORE=core,SCALES={},PRODUCTS={'ifs':('','','','IFS')})
 env=dict(argparse=argparse,runpy=SimpleNamespace(run_path=lambda *a:{'load_ingester':lambda:api}),HERE=Path('.'),PRODUCTS=('ifs','ifs-short'),GERMANY=(3.8,16.7,46.3,55.8),dt=clock,urllib=urllib,time=SimpleNamespace(sleep=lambda _:None),MAX_AGE_HOURS={'ifs':19,'ifs-short':16},global_grid=lambda step,b:([],[],{'step':step}),germany_hours=lambda m:list(range(0,145,3)) if m=='ifs-short' else list(range(0,145,3))+list(range(150,361,6)),Maps=Writer,ecmwf_high_index=high,publishable_cycle=lambda *a,**kw:True)
 exec(compile(module,str(p),'exec'),env)
 sys.argv=[str(p),'--model','ifs-short' if short else 'ifs','--output','not-written','--minimum-run',(short_cycle if short else cycle).isoformat()]+(['--germany'] if regional else [])+(['--ifs-fallback'] if fallback else [])
 try:env['main']()
 except Exception as e:return (type(e).__name__,reads,writes)
 return ('success',reads,writes)
for regional in (False,True):
 for fallback in (False,True):
  state,reads,writes=run_case(regional,fallback);assert state=='success',(state,reads)
  w=writes[0];expected=list(range(0,145,3))+list(range(150,361,6)) if regional else list(range(0,241,6))
  assert w.steps==expected and w.meta['grid']['step']==(.25 if fallback else .1)
  assert w.snow_event_requests==([('ifs-fallback-de' if fallback else 'ifs-de',.25 if fallback else .1,expected)] if regional else [])
  assert set(r[0] for r in reads)==({'combined'} if fallback else {'split'})
  if fallback:
   assert w.meta['sourceProduct']=='ifs-fallback'+('-de' if regional else '') and w.meta['sourceResolutionDegrees']==.25
   if not regional:assert w.points.meta['sourceProduct']=='ifs-fallback' and w.points.meta['sourceResolutionDegrees']==.25
  else:assert 'sourceProduct' not in w.meta
for mode in ('missing','incomplete'):
 assert run_case(True,True,mode)[0]=='IFSCyclePending'
assert run_case(True,False,'transport')[0]=='HTTPError'
print('PASS native 0.1 split vs 0.25 combined, full lead ranges, explicit provenance, incomplete/404 distinct from transport errors')

for regional in (False,True):
 for fallback in (False,True):
  state,reads,writes=run_case(regional,fallback,short=True);assert state=='success',(state,reads)
  w=writes[0];assert w.steps==(list(range(0,145,3)) if regional else list(range(0,91,6)))
  assert w.meta['grid']['step']==(.25 if fallback else .1)
  assert w.snow_event_requests==([('ifs-short-fallback-de' if fallback else 'ifs-short-de',.25 if fallback else .1,w.steps)] if regional else [])
  assert all(r[1]==short_cycle for r in reads)
  assert set(r[0] for r in reads)==({'combined'} if fallback else {'split'})
  if fallback:
   assert w.meta['sourceProduct']=='ifs-short-fallback'+('-de' if regional else '')
   assert w.meta['sourceResolutionDegrees']==.25
   if not regional:assert w.points.meta['sourceProduct']=='ifs-short-fallback'
  else:assert 'sourceProduct' not in w.meta
for mode in ('missing','incomplete'):assert run_case(True,True,mode,short=True)[0]=='IFSCyclePending'
assert run_case(True,False,'transport',short=True)[0]=='HTTPError'
print('PASS short cycle native/fallback complete prefixes, explicit distinct source product, no long branch, pending vs transport')

# A PR smoke must still decode a real complete archived source within its
# existing 48-hour budget; an unavailable newest inventory is not a decoder
# failure. The productive selector must never soften its source/age rules,
# and explicit access/rate limits or Retry-After always stop even in smoke.
from collections import Counter
import email.message
for short in (False,True):
 for kind in ('503','pending','disconnect','429','403','retryafter','retryafter404','all503'):
  for smoke in (False,True):
   reads=[];core={'temp2','wind'};new=short_cycle if short else cycle
   old=new-dt.timedelta(hours=12)
   def index(run,h):
    reads.append((run,h))
    if run==new or kind=='all503':
     if kind=='pending':raise env['IFSCyclePending']('exhausted unverified split indexes')
     if kind=='disconnect':raise OSError('remote disconnect')
     headers=email.message.Message()
     if kind.startswith('retryafter'):headers['Retry-After']='90'
     raise urllib.error.HTTPError('source',int(kind) if kind.isdigit() else 404 if kind=='retryafter404' else 503,'',headers,None)
    return list(core)
   space={'index':index};exec('def frame(run,h):\n return None,index(run,h)',space)
   api=dict(frame=space['frame'],selected=lambda r:[(None,(k,)) for k in r],CORE=core)
   env=dict(dt=clock,urllib=urllib,time=SimpleNamespace(sleep=lambda _:None),MAX_AGE_HOURS={'ifs':19,'ifs-short':16})
   exec(compile(ast.Module(body=[n for n in module.body if not isinstance(n,ast.FunctionDef) or n.name!='main'],type_ignores=[]),str(p),'exec'),env)
   try:
    result=env['choose_ready_native_ifs_short'](api,True,smoke=smoke,now=now) if short else env['choose_ready_native_ifs'](api,[0,3,240],smoke=smoke,now=lambda:now)
    got=result[0] if short else result
    assert smoke and kind in ('503','pending','disconnect') and got==old,(short,kind,smoke,got)
   except (urllib.error.HTTPError,OSError,env['IFSCyclePending']):
    assert not(smoke and kind in ('503','pending','disconnect')),(short,kind,smoke,reads)
    if kind in ('429','403','retryafter','retryafter404') or not smoke:assert all(r==new for r,h in reads),reads
print('PASS archived smoke-only transport recovery; strict production, denied/rate-limit/Retry-After, and no viable archive remain failures')

# Regression: independently verified maximum support is attached only to the
# full regional 0.1-degree IFS snapshot. An absent packed field, Short cycle,
# different resolution or domain cannot be mistaken for supported gusts.
for regional in (False,True):
 for fallback in (False,True):
  for short in (False,True):
   state,reads,writes=run_case(regional,fallback,short=short,gust=True)
   assert state=='success',(state,reads)
   w=writes[0]
   proof=w.meta.get('gustIntervalProof')
   if regional and not fallback and not short:
    assert proof=={'schema':1,'product':'ifs-native-10m-maximum-v1',
                   'run':w.meta['run'],'generated':w.meta['generated'],
                   'intervals':{'294':[288,294],'300':[294,300]}}
   else:assert proof is None

# Exact metadata from ECMWF original 31 Dec 12 UTC, +294h with a
# six-hour maximum (external raw-GRIB parity verified separately).
# Fake ecCodes adapter tests invalid metadata without creating a GRIB.
src=ast.parse(Path(__file__).with_name('ingest-ifs.py').read_text())
fn=next(n for n in src.body if isinstance(n,ast.FunctionDef) and n.name=='gust_interval_proof')
meta={'paramId':49,'stepType':'max','typeOfStatisticalProcessing':2,
      'indicatorOfUnitForTimeRange':1,'lengthOfTimeRange':6,
      'startStep':288,'endStep':294,'typeOfLevel':'heightAboveGround',
      'level':10,'units':'m s**-1','dataDate':20261231,'dataTime':1200}
ec=SimpleNamespace(codes_get_long=lambda d,k:int(d[k]),codes_get=lambda d,k:d[k])
scope={'ec':ec,'PRODUCT':'ifs','NATIVE_STEP':.1}
exec(compile(ast.Module(body=[fn],type_ignores=[]),'gust interval','exec'),scope)
check=scope['gust_interval_proof']
r=dt.datetime(2026,12,31,12,tzinfo=dt.timezone.utc)
assert check(meta,r,294)==[288,294]
for k,bad in {'paramId':165,'stepType':'instant','typeOfStatisticalProcessing':0,
              'indicatorOfUnitForTimeRange':0,'lengthOfTimeRange':3,'startStep':287,
              'endStep':300,'typeOfLevel':'surface','level':2,'units':'km h**-1',
              'dataDate':20261230,'dataTime':0}.items():
 assert check({**meta,k:bad},r,294) is None,k
for k in meta:assert check({a:b for a,b in meta.items() if a!=k},r,294) is None,k
assert check(meta,r,0) is None
scope['PRODUCT']='aifs';assert check(meta,r,294) is None
scope['PRODUCT']='ifs';scope['NATIVE_STEP']=None;assert check(meta,r,294) is None
print('PASS: regional IFS gust support is exact, snapshot-bound and absent when unverified')
