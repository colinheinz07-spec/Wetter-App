"""Workflow fixture checks, no GitHub writes. Run exact embedded Python and parse all shell."""
import contextlib,datetime as dt,io,json,re,subprocess,sys,tempfile,yaml
from pathlib import Path
local=Path(__file__).with_name('native-maps.yml')
workflow=local if local.exists() else Path(__file__).resolve().parents[1]/'.github/workflows/native-maps.yml'
w=yaml.safe_load(workflow.read_text()); steps=w['jobs']['import']['steps']
for j in w['jobs'].values():
 for step in j.get('steps',[]):
  if 'run' in step:subprocess.run(['bash','-n'],input=step['run'].encode(),check=True)
prepare=next(s['run'] for s in steps if s.get('name')=='Prepare disposable generated-data branch')
prior=re.search(r"python - \"\$dir\" \"\$MODEL\" <<'PY' > \"\$RUNNER_TEMP/native-previous\"\n(.*?)\nPY",prepare,re.S).group(1)
step=next(s['run'] for s in steps if s.get('name','').startswith('Publish separate IFS'))
validator=re.search(r"python - \"\$dir\" \"\$model\" \"\$1\" <<'PY'\n(.*?)\nPY",step,re.S).group(1)
now=dt.datetime.now(dt.timezone.utc);cycle=now.replace(hour=now.hour//12*12,minute=0,second=0,microsecond=0);generated=now.isoformat()
core=['temp2','dew','wind','slp','cloud','rainTotal'];global_hours=list(range(0,241,6));regional_hours=list(range(0,145,3))+list(range(150,361,6));
def meta(regional,step=.1,point=False):
 h=regional_hours if regional else global_hours
 return {'schema':3 if point else 2,'model':'IFS','grid':{'step':step},'run':cycle.isoformat(),'generated':generated,'hours':h,'frames':{str(x):core for x in h},'profileVersion':3,'pointProfileHorizonHours':36,**({'sourceResolutionDegrees':.25,'sourceProduct':'ifs-fallback'+('-de' if regional else '')} if step==.25 else {})}

def primary(data,model):
 old=subprocess.check_output;orig=sys.argv;out=io.StringIO();err=io.StringIO()
 def mocked(args,**kw):return json.dumps(data[args[-1].split(':')[-1]]).encode()
 subprocess.check_output=mocked;sys.argv=['-','unwritten',model]
 try:
  with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):exec(compile(prior,'workflow-primary','exec'),{})
 finally:subprocess.check_output=old;sys.argv=orig
 return out.getvalue().splitlines(),err.getvalue()
assert primary({'index.json':meta(False),'point-index.json':meta(False,point=True)},'ifs')[0]==[cycle.isoformat(),'240',cycle.isoformat()]
assert primary({'index.json':meta(False)},'ifs')[0]==['','',cycle.isoformat()]
assert primary({'index.json':meta(True)},'ifs-de')[0]==[cycle.isoformat(),'360',cycle.isoformat()]
wrong=meta(True);wrong['hours']=wrong['hours'][:-1];assert primary({'index.json':wrong},'ifs-de')[0]==['','','']
for regional in (False,True):
 for bad in (None,'grid','point_generation','hours','source_product'):
  if regional and bad=='point_generation':continue
  with tempfile.TemporaryDirectory() as d:
   m=meta(regional,.25);p=meta(False,.25,point=True)
   if bad=='grid':m['grid']['step']=.1
   if bad=='point_generation':p['generated']=cycle.isoformat() if generated!=cycle.isoformat() else now.isoformat()+'0'
   if bad=='hours':m['hours']=m['hours'][:-1]
   if bad=='source_product':m['sourceProduct']='ifs'
   Path(d,'index.json').write_text(json.dumps(m));Path(d,'point-index.json').write_text(json.dumps(p))
   orig=sys.argv;sys.argv=['-',d,'ifs-fallback'+('-de' if regional else ''),'new'];ok=True
   try:
    with contextlib.redirect_stdout(io.StringIO()):exec(compile(validator,'workflow-fallback','exec'),{})
   except AssertionError:ok=False
   finally:sys.argv=orig
   assert ok==(bad is None),(regional,bad)
print('PASS workflow shell, native prior/point repair floor, exact fallback horizons/resolution/provenance, mixed map/point generation rejected')
# 06/18 UTC uses its own 16h budget, independently of long-run branches.
short_cycle=(now-dt.timedelta(hours=6)).replace(hour=((now-dt.timedelta(hours=6)).hour//12)*12,minute=0,second=0,microsecond=0)+dt.timedelta(hours=6)
def short_meta(regional,lead,step=.1,point=False):
 h=list(range(0,lead+1,3 if regional else 6))
 return {**meta(regional,step,point),'run':short_cycle.isoformat(),'hours':h,'frames':{str(x):core for x in h},**({'sourceResolutionDegrees':.25,'sourceProduct':'ifs-short-fallback'+('-de' if regional else '')} if step==.25 else {})}
assert primary({'index.json':short_meta(True,120)},'ifs-short-de')[0]==[short_cycle.isoformat(),'120',short_cycle.isoformat()]
assert primary({'index.json':short_meta(False,90),'point-index.json':short_meta(False,90,point=True)},'ifs-short')[0]==[short_cycle.isoformat(),'90',short_cycle.isoformat()]
assert primary({'index.json':short_meta(False,90)},'ifs-short')[0]==['','',short_cycle.isoformat()]
for reg,lead in ((False,90),(True,90),(True,144)):
 for bad in (None,'hole','wrong_run','wrong_product','over_age','wrong_step','point_generation'):
  if reg and bad=='point_generation':continue
  with tempfile.TemporaryDirectory() as d:
   m=short_meta(reg,lead,.25);p=short_meta(False,90,.25,True)
   if bad=='hole':m['hours'].pop(2)
   if bad=='wrong_run':m['run']=cycle.isoformat()
   if bad=='wrong_product':m['sourceProduct']='ifs-fallback'+('-de' if reg else '')
   if bad=='over_age':m['run']=(short_cycle-dt.timedelta(hours=24)).isoformat()
   if bad=='wrong_step':m['grid']['step']=.1
   if bad=='point_generation':p['generated']=(now-dt.timedelta(seconds=1)).isoformat()
   Path(d,'index.json').write_text(json.dumps(m));Path(d,'point-index.json').write_text(json.dumps(p))
   orig=sys.argv;sys.argv=['-',d,'ifs-short-fallback'+('-de' if reg else ''),'new'];ok=True
   try:
    with contextlib.redirect_stdout(io.StringIO()):exec(compile(validator,'workflow-short-fallback','exec'),{})
   except AssertionError:ok=False
   finally:sys.argv=orig
   assert ok==(bad is None),(reg,lead,bad)
print('PASS short fallback strict run, complete prefix, 16h bound, no cross-product overwrite; same-cycle native point repair floor')
