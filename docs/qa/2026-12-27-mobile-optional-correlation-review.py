"""Local-only review runner: no GitHub workflows, no weather network calls."""
import contextlib, gzip, hashlib, io, json, os, re, subprocess, sys, tempfile, types
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
import yaml
import numpy  # preload; patch.dict(sys.modules) must not reload NumPy

root=Path(__file__).parent
before=root/'before';after=root/'after'
sys.path.insert(0,str(after/'scripts'))
import weather_qa_log as qa
names=('mobile-radar.yml','mobile-observations.yml','mobile-live.yml')
for name in names:
    p=Path('.github/workflows')/name
    old=yaml.load((before/p).read_text(),Loader=yaml.BaseLoader)
    new=yaml.load((after/p).read_text(),Loader=yaml.BaseLoader)
    assert old['on']['schedule']==new['on']['schedule']
    assert old['on']['push']==new['on']['push']
    assert old['permissions']==new['permissions']
    assert old.get('concurrency')==new.get('concurrency')
    assert set(old['jobs'])==set(new['jobs'])
    inputs=new['on']['workflow_dispatch']['inputs']
    assert set(inputs)=={'slot_utc','tick_id'}
    assert all(x['default']=='' and x['required']=='false' and x['type']=='string' for x in inputs.values())
    for key in new['jobs']:
        prior,job=old['jobs'][key],new['jobs'][key]
        for meta in ('runs-on','timeout-minutes','concurrency','strategy','uses'):
            assert prior.get(meta)==job.get(meta),(name,key,meta)
        for step in job.get('steps',[]):
            if 'run' in step:
                # The shell runner receives expressions resolved by Actions.
                body=re.sub(r'\$\{\{.*?\}\}','EXPR',step['run'])
                subprocess.run(['bash','-n'],input=body,text=True,check=True)
    # No new explicit dispatches, no schedule change, only QA env+logs.
    assert '/dispatches' not in (after/p).read_text()
for p in (after/'scripts').glob('*.py'):
    compile(p.read_text(),str(p),'exec')
print('PASS: three existing YAML workflow schemas, optional blank inputs, unchanged schedule/push/job structure; bash -n; Python compile')

base={'WEATHER_QA_ACTIVE':'1','WEATHER_QA_WORKFLOW':'mobile-radar.yml',
      'GITHUB_EVENT_NAME':'workflow_dispatch','GITHUB_RUN_ID':'123','GITHUB_RUN_ATTEMPT':'1','GITHUB_SHA':'a'*40}
slot='2026-12-27T20:10:00Z';tick='weather-pipeline-v1/'+slot+'/mobile-radar.yml'
def events(fn,env):
    buf=io.StringIO()
    with patch.dict(os.environ,env,clear=True),contextlib.redirect_stdout(buf): fn()
    return [json.loads(x.split(' ',1)[1]) for x in buf.getvalue().splitlines() if x.startswith('WETTERNAH_QA {')]
x=events(lambda:qa.emit('qa_dispatch_context'),base)[0]
assert x['slot_utc'] is None and x['tick_id'] is None and x['context_status']=='unassigned-legacy'
for event in ('schedule','push'):
    assert events(lambda:qa.emit('qa_dispatch_context'),{**base,'GITHUB_EVENT_NAME':event})[0]['slot_utc'] is None
new={**base,'WEATHER_QA_SLOT_UTC':slot,'WEATHER_QA_TICK_ID':tick}
x=events(lambda:qa.emit('qa_dispatch_context'),new)[0]
assert x['slot_utc']==slot and x['tick_id']==tick and x['context_status']=='claimed-not-independently-verified'
for changes in ({'WEATHER_QA_TICK_ID':''},{'WEATHER_QA_SLOT_UTC':'2026-12-27T20:11:00Z'},
                {'WEATHER_QA_TICK_ID':'wrong'},{'GITHUB_EVENT_NAME':'schedule'},
                {'WEATHER_QA_SLOT_UTC':'not-a-time'}):
    x=events(lambda:qa.emit('qa_dispatch_context'),{**new,**changes})[0]
    assert x['slot_utc'] is None and x['tick_id'] is None and x['context_status']=='invalid'
assert events(lambda:qa.emit('qa_dispatch_context'),{**new,'WEATHER_QA_ACTIVE':'0'})==[]
# Nonserializable facts are telemetry-only and do not throw.
with patch.dict(os.environ,new,clear=True), contextlib.redirect_stdout(io.StringIO()) as out:
    qa.emit('qa_import_completed',x=object())
assert 'unavailable' in out.getvalue()
with tempfile.TemporaryDirectory() as td:
    path=Path(td)/'packet.json.gz';path.write_bytes(b'local synthetic output')
    items=events(lambda:qa.publish('mobile-radar-ry','a'*40,'b'*40,path,'push-confirmed','2026-12-27T20:11:00Z'),new)
    x=items[0];assert x['artifact_sha256']==hashlib.sha256(path.read_bytes()).hexdigest()
    assert x['push_confirmed_at']=='2026-12-27T20:11:00Z' and x['independent_manifest_verified'] is False
    x=events(lambda:qa.publish('mobile-radar-ry','a'*40,'a'*40,path,'unchanged'),new)[0]
    assert x['status']=='unchanged' and x['push_confirmed_at'] is None
    x=events(lambda:qa.publish('mobile-radar-ry','bad','b'*40,path,'push-confirmed'),new)[0]
    assert x['status']=='unknown'
    x=events(lambda:qa.publish('mobile-radar-ry','a'*40,'b'*40,path/'missing','push-confirmed'),new)[0]
    assert x['status']=='unknown'
print('PASS: legacy manual/schedule context, valid/invalid claims, nonfatal telemetry, exact local artifact SHA, unchanged not push, push not independent consumer proof')

# Mocked control-flow checks only. Dependencies stubbed; actual decode/network
# NEVER invoked. Same synthesized output fixture before vs after logging.
dummy=types.ModuleType('h5py');geo=types.ModuleType('pyproj');geo.CRS=object;geo.Transformer=object
def load_code(tree,name):
    f=tree/'scripts'/name;ns={'__name__':'review','__file__':str(f)}
    with patch.dict(sys.modules,{'h5py':dummy,'pyproj':geo}):
        exec(compile(f.read_text(),str(f),'exec'),ns)
    return ns
class Resp:
    def __enter__(self):return self
    def __exit__(self,*args):return None
    def read(self):return b'synthetic upstream bytes'
# Fixed valid timestamp fabricated only as clear synthetic test input; actual
# producer's freshness check uses this now. No weather case or source claim.
valid=datetime.now(timezone.utc).isoformat()
payload={'schema':1,'product':'RY','source':'synthetic-test','time':valid,'grid':{},'intervalMinutes':5,'amount':'AA=='}
results=[]
for tree in (before,after):
    n=load_code(tree,'ingest-radar-points.py');n['decode']=lambda blob,now:payload
    with tempfile.TemporaryDirectory() as td:
        cwd=Path.cwd();os.chdir(td)
        try:
            Path('data').mkdir()
            with patch.object(n['urllib'].request,'urlopen',return_value=Resp()) as calls:
                es=events(n['main'],new)
                assert calls.call_count==1
            results.append((Path('data/radar-points.json.gz').read_bytes(),es))
        finally:os.chdir(cwd)
assert results[0][0]==results[1][0]
assert results[0][1]==[]
assert [x['event'] for x in results[1][1]]==['qa_source_checked','qa_import_completed']
assert results[1][1][0]['source_sha256']==hashlib.sha256(b'synthetic upstream bytes').hexdigest()
assert results[1][1][1]['artifact_sha256']==hashlib.sha256(results[1][0]).hexdigest()
print('PASS: RY stubbed single fetched input, byte-identical old/new output, exact hash events')

# Existing RUC early no-new path: no decode and no upstream file download.
# Remote helper functions are local test doubles; only its runs list used.
oldrun='2026-12-27T19:00'
def forbidden(*args,**kwargs):raise AssertionError('No real download/decode permitted')
fake={k:forbidden for k in ('get','folder','filename','coords','decode')}
fake['runs']=lambda p:[oldrun]
for tree in (before,after):
    n=load_code(tree,'ingest-ruc-live.py')
    with tempfile.TemporaryDirectory() as td,patch.object(n['runpy'],'run_path',return_value=fake),patch.object(sys,'argv',['ingest-ruc-live.py','--output',td,'--previous-run','2026-12-27T19:00:00+00:00']):
        es=events(n['main'],{**base,'WEATHER_QA_WORKFLOW':'mobile-live.yml'})
        assert not (Path(td)/'index.json').exists()
    if tree==before:assert es==[]
    else:
        assert [x['event'] for x in es]==['qa_source_listing','qa_source_checked']
        assert es[-1]['outcome']=='no-newer-complete-analysis' and es[-1]['identity_strength']=='nominal-only'
print('PASS: RUC mocked no-new branch unchanged, no output/download, explicit nominal source outcome')

# Radar-history mocked source listing/one validated interval. Preserve the
# actual selection/reconciliation and output serialization; mock only raw
# provider/optional enrichment inputs. Compare decoded output (gzip time mtime
# is intentionally unrelated). No source downloads.
fixed=datetime(2026,12,27,20,10,tzinfo=timezone.utc)
class Frozen(datetime):
    @classmethod
    def now(cls,tz=None):return fixed if tz is not None else fixed.replace(tzinfo=None)
end=int(fixed.timestamp())
history_results=[]
for tree in (before,after):
    n=load_code(tree,'ingest-radar-history.py')
    n['listing']=lambda product,now: {end:'synthetic://ry'} if product=='ry' else {}
    fetched=[]
    def read(url):
        fetched.append(url);assert url=='synthetic://ry';return b'synthetic history input'
    n['read']=read
    n['decode']=lambda b,product,t:{'product':'RY','start':t-300,'end':t,'rows':[]}
    n['read_previous']=lambda:None
    n['validated_previous']=lambda *args,**kwargs:[]
    n['supplement_rolling_ry']=lambda *args:([],None)
    n['quality_previous']=lambda *args:[]
    n['radar_quality']=lambda *args:None
    with tempfile.TemporaryDirectory() as td:
        cwd=Path.cwd();os.chdir(td)
        try:
            with patch.object(n['dt'],'datetime',Frozen):
                es=events(n['main'],{**base,'WEATHER_QA_WORKFLOW':'mobile-observations.yml'})
            assert fetched==['synthetic://ry']
            data=json.loads(gzip.decompress(Path('data/radar-history.json.gz').read_bytes()))
            ledger=json.loads(gzip.decompress(Path('data/radar-rolling-ledger.json.gz').read_bytes()))
            history_results.append((data,ledger,es))
        finally:os.chdir(cwd)
assert history_results[0][:2]==history_results[1][:2]
assert history_results[0][2]==[]
assert [x['event'] for x in history_results[1][2]]==['qa_source_listing','qa_source_checked','qa_import_completed']
assert history_results[1][2][1]['identity_strength']=='partial-direct-inputs-plus-previous-packet'
assert history_results[1][2][1]['latest_fetched_ry_hashes']==[hashlib.sha256(b'synthetic history input').hexdigest()]
print('PASS: history mocked single fetched input, identical decoded history/rolling ledger, explicit partial source identity')
