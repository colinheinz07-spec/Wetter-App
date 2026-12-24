"""Optional transport repair for an already-published native regional snapshot.

No meteorological data are computed or updated. Never replace a newer ref or
a mismatched source generation. Reuse the native-map workflow's existing lane.
"""
import argparse,datetime as dt,hashlib,importlib.util,json,subprocess,tempfile
from pathlib import Path
SCRIPT=Path(__file__).resolve().parent
ALLOWED={'icon-d2-de':('ICON-D2',18),'icon-eu-de':('ICON-EU',24),'ifs-de':('IFS',24),'ifs-short-de':('IFS',24),'ifs-fallback-de':('IFS',24),'ifs-short-fallback-de':('IFS',24),'gfs-de':('GFS',24)}
BOT='41898282+github-actions[bot]@users.noreply.github.com'
REPO='colinheinz07-spec/Wetter-App'
def git(root,*args,raw=False):
    value=subprocess.check_output(['git','-C',str(root),*args],stderr=subprocess.DEVNULL,timeout=240)
    return value if raw else value.decode().strip()
def load(name):
    spec=importlib.util.spec_from_file_location(name,SCRIPT/(name+'.py'));m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
def tree_metadata(tree):
    return json.loads(subprocess.check_output(['gh','api',f'repos/{REPO}/git/trees/{tree}?recursive=1'],stderr=subprocess.DEVNULL,timeout=45))
def eligible_files(m,mod):
    run=int(dt.datetime.fromisoformat(m['run'].replace('Z','+00:00')).timestamp());out=set()
    for h in m['hours']:
        if h>123:continue
        eligible=mod.FIELDS if (run+h*3600)%10800==0 else mod.HOURLY if h<=72 else set()
        out.update(f'{h}-{k}.json.gz' for k in eligible.intersection(m['frames'][str(h)]))
    return out
def backfill(root,remote,product,now=None,publish=True,metadata=tree_metadata):
    root=Path(root);now=now or dt.datetime.now(dt.timezone.utc);name,age=ALLOWED[product];ref='refs/heads/generated-native-'+product;subject='Generated native map snapshot '+product
    root.mkdir(parents=True,exist_ok=True);git(root,'init');git(root,'remote','add','origin',remote)
    old_line=git(root,'ls-remote','origin',ref)
    if not old_line:return 'missing_native'
    old=old_line.split()[0];git(root,'fetch','--depth=1','--filter=blob:none','origin',ref)
    if git(root,'rev-parse','FETCH_HEAD')!=old:return 'changed_native'
    if git(root,'show','-s','--format=%s',old)!=subject or git(root,'show','-s','--format=%ae',old)!=BOT or any(l.startswith('parent ') for l in git(root,'cat-file','-p',old).splitlines()):return 'invalid_native_origin'
    names=set(git(root,'ls-tree','-r','--name-only',old).splitlines())
    native=git(root,'show',old+':index.json',raw=True);m=json.loads(native);digest=hashlib.sha256(native).hexdigest()
    run=dt.datetime.fromisoformat(m['run'].replace('Z','+00:00'));generated=dt.datetime.fromisoformat(m['generated'].replace('Z','+00:00'))
    if not (m.get('schema')==2 and m.get('model')==name and run.utcoffset()==generated.utcoffset()==dt.timedelta(0) and run<=generated<=now+dt.timedelta(minutes=5) and dt.timedelta(0)<=now-run<=dt.timedelta(hours=age)):return 'not_eligible'
    if 'fallback' in product and not (m.get('sourceProduct')==product and m.get('sourceResolutionDegrees')==m['grid']['step']==.25):return 'invalid_fallback'
    if not m.get('hours') or m['hours'][0]!=0 or not all(type(h)==int and h>=0 and (i==0 or h>m['hours'][i-1]) for i,h in enumerate(m['hours'])):return 'invalid_hours'
    bundle=load('build-warning-bundle');eligible=eligible_files(m,bundle)
    if not eligible or not eligible<=names:return 'incomplete_source_inventory'
    if 'warning-bundle/index.json' in names:
        b=json.loads(git(root,'show',old+':warning-bundle/index.json',raw=True))
        shards=b.get('shards',[])
        members=[n for shard in shards for n in shard['members']]
        valid=(b.get('schema')==1 and b.get('run')==m['run'] and b.get('generated')==m['generated'] and b.get('nativeManifestSha256')==digest and len(members)==len(set(members)) and eligible<=set(members) and all(0<shard['bytes']<=bundle.MAX_SHARD and 'warning-bundle/'+shard['file'] in names for shard in shards))
        return 'already_present' if valid else 'invalid_existing_bundle'
    marker='warning-bundle/unavailable.json'
    if marker in names:
        previous=json.loads(git(root,'show',old+':'+marker,raw=True))
        if previous.get('nativeManifestSha256')==digest and previous.get('reason')=='size_budget':return 'size_budget_already'
        return 'existing_unknown_marker'
    if any(n.startswith('warning-bundle/') for n in names):return 'unknown_existing_bundle'
    # One tree metadata read gives a deterministic byte bound before checkout.
    tree_sha=git(root,'show','-s','--format=%T',old);tree=metadata(tree_sha)
    if tree.get('sha')!=tree_sha or tree.get('truncated') is not False:return 'unknown_tree_size'
    blobs={x['path']:x['size'] for x in tree['tree'] if x['type']=='blob' and type(x.get('size'))==int and x['size']>=0}
    if set(blobs)!=names or len(blobs)>50000:return 'unknown_tree_size'
    raw=sum(n for p,n in blobs.items() if p.endswith(('.json','.json.gz')))
    bound=raw+sum(blobs[p]+512 for p in eligible)+1024*1024
    if raw>=1_500_000_000:return 'source_size_budget'
    git(root,'read-tree',old)
    if bound>=bundle.MAX_SNAPSHOT:
        # Exact native index and tree remain unchanged. Deterministic
        # budget marker prevents pointless repeated optional jobs.
        result=None
    else:
        git(root,'checkout-index','-a','-f')
        if (root/'index.json').read_bytes()!=native:return 'changed_native'
        size=load('check-native-snapshot-size');size.check_size(root)
        result=bundle.build(root)
        if result is not None and result['nativeManifestSha256']!=digest:raise ValueError('bundle source hash mismatch')
        size.check_size(root)
    if result is None:
        (root/'warning-bundle').mkdir(exist_ok=False);(root/marker).write_text(json.dumps({'schema':1,'reason':'size_budget','run':m['run'],'generated':m['generated'],'nativeManifestSha256':digest},separators=(',',':')))
    git(root,'add','--','warning-bundle');tree=git(root,'write-tree')
    changed=git(root,'diff','--name-only',old,tree).splitlines()
    if not changed or not all(p.startswith('warning-bundle/') for p in changed) or git(root,'show',tree+':index.json',raw=True)!=native:raise ValueError('source tree changed')
    git(root,'config','user.name','github-actions[bot]');git(root,'config','user.email',BOT)
    commit=git(root,'commit-tree',tree,'-m',subject)
    if publish:git(root,'push','--force-with-lease='+ref+':'+old,'origin',commit+':'+ref)
    return 'bundle_added' if result is not None else 'size_budget'
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('remote');p.add_argument('products',nargs='+',choices=ALLOWED);args=p.parse_args()
    for product in args.products:
        try:
            with tempfile.TemporaryDirectory() as td: result=backfill(td,args.remote,product)
            print(product,result,flush=True)
            if result in ('bundle_added','size_budget'):break
        except Exception as e:
            print(product,'optional_backfill_failed',type(e).__name__,flush=True);break
