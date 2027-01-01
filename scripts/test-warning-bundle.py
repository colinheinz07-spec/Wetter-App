import hashlib,json,runpy,tempfile,zipfile
from pathlib import Path
build=runpy.run_path(str(Path(__file__).with_name('build-warning-bundle.py')))['build']
with tempfile.TemporaryDirectory() as t:
 p=Path(t);m={'schema':2,'run':'2026-12-24T00:00:00+00:00','generated':'2026-12-24T06:00:00+00:00','hours':[0,1,3,72,73,123,126],'frames':{str(h):['temp2','wind','gust','cloud','rainTotal'] for h in [0,1,3,72,73,123,126]}}
 (p/'index.json').write_text(json.dumps(m));original={}
 for h in m['hours']:
  for k in m['frames'][str(h)]:
   f=p/f'{h}-{k}.json.gz';f.write_bytes(f'{h}-{k}'.encode()*10);original[f.name]=f.read_bytes()
 assert build(p,limit=1) is None and not (p/'warning-bundle').exists()
 b=build(p,shard_limit=4096);assert len(b['shards'])>1
 assert b['nativeManifestSha256']==hashlib.sha256((p/'index.json').read_bytes()).hexdigest()
 result={}
 for s in b['shards']:
  z=p/'warning-bundle'/s['file'];assert z.stat().st_size==s['bytes']<4096 and hashlib.sha256(z.read_bytes()).hexdigest()==s['sha256']
  with zipfile.ZipFile(z) as f:
   for name in f.namelist():assert name not in result;result[name]=f.read(name)
 assert all(result[n]==original[n] for n in result)
 assert '1-wind.json.gz' not in result and '1-gust.json.gz' in result and '73-temp2.json.gz' not in result and '123-temp2.json.gz' in result and '126-temp2.json.gz' not in result
 assert '1-cloud.json.gz' not in result and '3-wind.json.gz' in result
 assert all((p/n).read_bytes()==v for n,v in original.items())
print('Native warning bundle: byte equality, horizon, budget, chunks and native file preservation passed')

# GFS optional evidence belongs to the exact source generation and native window.
with tempfile.TemporaryDirectory() as t:
 p=Path(t);m={'schema':2,'model':'GFS','ptypeBasis':'gfs-category-legacy-unbound-v0','run':'2027-01-01T00:00:00+00:00','generated':'2027-01-01T06:00:00+00:00','hours':[13,18,73,75,126],'scales':{'gfsInstantPtype':1,'gfsIntervalFlags':1,'gfsFrozenPercent':.1,'gfsPrecipRate':.1},'frames':{str(h):['temp2','wind','rainTotal','gfsInstantPtype','gfsIntervalFlags','gfsFrozenPercent','gfsPrecipRate'] for h in [13,18,73,75,126]}}
 m['gfsPhaseSupport']={'schema':2,'product':'gfs-phase-support-v2','legacyPhaseField':'ptype','instantPtypeField':'gfsInstantPtype','run':m['run'],'generated':m['generated'],'instantFields':['gfsInstantPtype','gfsFrozenPercent','gfsPrecipRate'],'intervalFlags':{'13':[12,13],'18':[12,18],'73':[72,73],'75':[72,75],'126':[120,126]}}
 (p/'index.json').write_text(json.dumps(m));orig={}
 for h in m['hours']:
  for k in m['frames'][str(h)]:
   f=p/f'{h}-{k}.json.gz';f.write_bytes(f'{h}-{k}'.encode());orig[f.name]=f.read_bytes()
 b=build(p);members={n for x in b['shards'] for n in x['members']}
 for h in (13,18,75):assert all(f'{h}-{k}.json.gz' in members for k in ('gfsInstantPtype','gfsIntervalFlags','gfsFrozenPercent','gfsPrecipRate'))
 for h in (73,126):assert not any(f'{h}-{k}.json.gz' in members for k in ('gfsInstantPtype','gfsIntervalFlags','gfsFrozenPercent','gfsPrecipRate'))
 helper=runpy.run_path(str(Path(__file__).with_name('build-warning-bundle.py')))['gfs_support_fields'];assert helper(m,13)=={'gfsInstantPtype','gfsIntervalFlags','gfsFrozenPercent','gfsPrecipRate'}
 for key in ('run','generated','product','schema','legacyPhaseField','instantPtypeField'):
  import copy
  bad=copy.deepcopy(m);bad['gfsPhaseSupport'][key]='invalid';assert not helper(bad,13)
 bad=copy.deepcopy(m);bad['gfsPhaseSupport']['intervalFlags']['13']=[12,14];assert helper(bad,13)=={'gfsInstantPtype','gfsFrozenPercent','gfsPrecipRate'}
 print('PASS: generation-specific optional GFS warning fields; horizon/legacy core unchanged')
