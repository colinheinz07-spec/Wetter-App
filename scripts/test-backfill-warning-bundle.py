import importlib.util,subprocess,tempfile,json,datetime as dt,hashlib,zipfile
from pathlib import Path
p=Path(__file__).with_name('backfill-warning-bundle.py');spec=importlib.util.spec_from_file_location('b',p);b=importlib.util.module_from_spec(spec);spec.loader.exec_module(b)
def g(root,*args,raw=False):
 out=subprocess.check_output(['git','-C',str(root),*args],stderr=subprocess.DEVNULL);return out if raw else out.decode().strip()
now=dt.datetime(2026,12,24,16,tzinfo=dt.timezone.utc)
with tempfile.TemporaryDirectory() as d:
 d=Path(d);origin=d/'origin';origin.mkdir();g(origin,'init','--bare')
 work=d/'work';work.mkdir();g(work,'init');g(work,'config','user.name','github-actions[bot]');g(work,'config','user.email',b.BOT)
 m={'schema':2,'model':'GFS','run':'2026-12-24T06:00:00+00:00','generated':'2026-12-24T12:49:57+00:00','hours':[0,3],'frames':{'0':['temp2'],'3':['gust']}}
 native=json.dumps(m,separators=(',',':')).encode();(work/'index.json').write_bytes(native);(work/'0-temp2.json.gz').write_bytes(b'actual compressed field bytes fixture 1');(work/'3-gust.json.gz').write_bytes(b'field bytes fixture 2');(work/'unrelated.json').write_text('must be unchanged')
 g(work,'add','.');tree=g(work,'write-tree');old=g(work,'commit-tree',tree,'-m','Generated native map snapshot gfs-de');ref='refs/heads/generated-native-gfs-de';g(work,'push',str(origin),old+':'+ref)
 def metadata(tree):
  items=[]
  for line in g(origin,'ls-tree','-r','-l',tree).splitlines():
   left,path=line.split('\t');_,typ,sha,size=left.split();items.append({'type':typ,'path':path,'size':int(size),'sha':sha})
  return {'sha':tree,'tree':items,'truncated':False}
 result=b.backfill(d/'unknown',str(origin),'gfs-de',now,metadata=lambda tree:{'sha':tree,'truncated':True,'tree':[]})
 assert result=='unknown_tree_size' and g(origin,'rev-parse',ref)==old
 result=b.backfill(d/'expired',str(origin),'gfs-de',now+dt.timedelta(days=2),metadata=metadata)
 assert result=='not_eligible' and g(origin,'rev-parse',ref)==old
 result=b.backfill(d/'repair',str(origin),'gfs-de',now,metadata=metadata);assert result=='bundle_added'
 new=g(origin,'rev-parse',ref);assert new!=old and g(origin,'show',new+':index.json',raw=True)==native
 assert g(origin,'show','-s','--format=%s',new)=='Generated native map snapshot gfs-de'
 assert not any(l.startswith('parent ') for l in g(origin,'cat-file','-p',new).splitlines())
 assert all(x.startswith('warning-bundle/') for x in g(origin,'diff','--name-only',old,new).splitlines())
 desc=json.loads(g(origin,'show',new+':warning-bundle/index.json',raw=True));assert desc['nativeManifestSha256']==hashlib.sha256(native).hexdigest()
 import io
 for shard in desc['shards']:
  raw=g(origin,'show',new+':warning-bundle/'+shard['file'],raw=True);assert hashlib.sha256(raw).hexdigest()==shard['sha256']
  with zipfile.ZipFile(io.BytesIO(raw)) as z:
   for name in shard['members']:assert z.read(name)==g(origin,'show',old+':'+name,raw=True)
 assert b.backfill(d/'again',str(origin),'gfs-de',now,metadata=metadata)=='already_present'
 assert g(origin,'rev-parse',ref)==new
 # A separately advancing source ref rejects the exact old lease. No
 # generated meteorology bytes of the newer snapshot may be overwritten.
 next_commit=g(work,'commit-tree',tree,'-m','Generated native map snapshot gfs-de new')
 g(work,'push','--force',str(origin),next_commit+':'+ref)
 def raced_metadata(tree):
  result=metadata(tree);g(work,'push','--force',str(origin),new+':'+ref);return result
 # Existing unexpected subject is refused before metadata or publication.
 assert b.backfill(d/'invalid',str(origin),'gfs-de',now,metadata=raced_metadata)=='invalid_native_origin'
 assert g(origin,'rev-parse',ref)==next_commit
 # A real force-with-lease conflict: original valid snapshot is restored,
 # another valid parentless source generation advances while we verify size.
 g(work,'push','--force',str(origin),old+':'+ref)
 next_m={**m,'generated':'2026-12-24T13:00:00+00:00'}
 (work/'index.json').write_text(json.dumps(next_m))
 g(work,'add','.');next_tree=g(work,'write-tree');next_valid=g(work,'commit-tree',next_tree,'-m','Generated native map snapshot gfs-de')
 def advance(tree):
  result=metadata(tree);g(work,'push','--force',str(origin),next_valid+':'+ref);return result
 try:b.backfill(d/'raced',str(origin),'gfs-de',now,metadata=advance);raise AssertionError('stale lease accepted')
 except subprocess.CalledProcessError:pass
 assert g(origin,'rev-parse',ref)==next_valid
 assert json.loads(g(origin,'show',next_valid+':index.json'))==next_m
print('PASS exact original tree preserved, bundle added once and byte verified, invalid/expired/unknown budget unchanged, concurrent valid source lease preserved; no remote Git calls')
