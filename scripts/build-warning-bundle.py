"""Package native regional warning input without changing its field values.

Each shard is a normal ZIP of the original compressed field packets. The
optional manifest is tied to the exact native manifest and generation. No
partial bundle is advertised. Existing native files remain authoritative.
"""
import argparse,datetime as dt,hashlib,json,re,zipfile
from pathlib import Path

FIELDS={'temp2','dew','wind','gust','visibility','ww','ptype','rainTotal','convTotal','tground','rh2','mlcape','mucape','mlcin','s06','orog','u850','v850','rh850','z850','ship','stp','snowWaterTotal','snowGspTotal','snowConTotal'}
HOURLY={'rainTotal','temp2','gust','ww','ptype','tground','rh2','snowWaterTotal','snowGspTotal','snowConTotal'}
MAX_SHARD=8*1024*1024
# Keep the existing native publication ceiling and a 10MB safety margin.
MAX_SNAPSHOT=1_490_000_000

# GFS optional evidence is generation-bound. A malformed record cannot
# widen the legacy warning input or force the full native product to fail.
GFS_SUPPORT_FIELDS={'gfsInstantPtype':1,'gfsIntervalFlags':1,'gfsFrozenPercent':.1,'gfsPrecipRate':.1}
def gfs_support_fields(m,h):
    q=m.get('gfsPhaseSupport')
    if m.get('model')!='GFS' or m.get('ptypeBasis')!='gfs-category-legacy-unbound-v0' or not isinstance(q,dict) or q.get('schema')!=2 or q.get('product')!='gfs-phase-support-v2' or q.get('legacyPhaseField')!='ptype' or q.get('instantPtypeField')!='gfsInstantPtype' or q.get('run')!=m.get('run') or q.get('generated')!=m.get('generated'):return set()
    fs=q.get('instantFields');win=q.get('intervalFlags');keys=m.get('frames',{}).get(str(h),());scales=m.get('scales',{})
    if not isinstance(fs,list) or not isinstance(win,dict) or not all(k in ('gfsInstantPtype','gfsFrozenPercent','gfsPrecipRate') for k in fs):return set()
    out={k for k in fs if k in keys and scales.get(k)==GFS_SUPPORT_FIELDS[k]}
    pair=win.get(str(h))
    if isinstance(pair,list) and len(pair)==2 and type(pair[0]) is int and type(pair[1]) is int and 0<=pair[0]<h and pair[1]==h and 'gfsIntervalFlags' in keys and scales.get('gfsIntervalFlags')==1:out.add('gfsIntervalFlags')
    return out

def digest(path):
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

def build(root,limit=MAX_SNAPSHOT,shard_limit=MAX_SHARD):
    root=Path(root);source=root/'index.json';m=json.loads(source.read_text()); files=[]
    if m['schema']!=2:raise ValueError('unsupported native manifest')
    run=int(dt.datetime.fromisoformat(m['run'].replace('Z','+00:00')).timestamp())
    for h in m['hours']:
        if type(h)!=int or h<0:raise ValueError('invalid native hour')
        # The existing warning reader uses 3h boundaries through now+96h
        # and hourly precip/snow inputs through now+48h. Maximum source
        # age is 24h. All other fields remain in the native original product.
        if h>123:continue
        eligible=FIELDS if (run+h*3600)%10800==0 else HOURLY if h<=72 else set()
        if eligible:eligible=eligible|gfs_support_fields(m,h)
        for k in sorted(eligible.intersection(m['frames'][str(h)])):
            p=root/f'{h}-{k}.json.gz'
            if not p.is_file():raise ValueError(f'missing native packet {p.name}')
            files.append(p)
    if not files:raise ValueError('no eligible warning packets')
    # Optional: never interfere with a valid native model publication.
    raw=sum(p.stat().st_size for p in root.rglob('*') if p.is_file() and (p.name.endswith('.json') or p.name.endswith('.json.gz')))
    # ZIP per-file overhead and metadata; conservatively reserve 512B per item.
    if raw+sum(p.stat().st_size+512 for p in files)+1024*1024>=limit:
        print('warning bundle omitted: existing native size budget',flush=True);return None
    dest=root/'warning-bundle';dest.mkdir(exist_ok=False)
    shards=[];group=[];size=0
    def emit():
        if not group:return
        filename=f'{len(shards):03d}.zip';p=dest/filename
        with zipfile.ZipFile(p,'w',compression=zipfile.ZIP_STORED) as z:
            for f in group:z.write(f,f.name)
        if p.stat().st_size>shard_limit:raise ValueError('shard limit exceeded')
        shards.append(dict(file=filename,bytes=p.stat().st_size,sha256=digest(p),members=[f.name for f in group]))
    for p in files:
        amount=p.stat().st_size+512
        if amount>=shard_limit:raise ValueError('single field exceeds bundle limit')
        if group and size+amount>=shard_limit:emit();group=[];size=0
        group.append(p);size+=amount
    emit()
    result=dict(schema=1,run=m['run'],generated=m['generated'],nativeManifestSha256=digest(source),shards=shards)
    manifest=dest/'index.json';manifest.write_text(json.dumps(result,separators=(',',':')))
    print('warning bundle',len(files),'fields',len(shards),'shards',sum(x['bytes'] for x in shards),'bytes',flush=True)
    return result

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('root');a=p.parse_args();build(a.root)
