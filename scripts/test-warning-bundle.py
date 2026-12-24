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
