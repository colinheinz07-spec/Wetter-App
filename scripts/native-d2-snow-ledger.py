"""Optional hourly snow-amount evidence from existing D2 regional map packets.

No new source downloads: use only the validated native packed inputs at the
same validity time. The existing warning ratio is evaluated in exact units.
Missing observations remain missing; this is model forecast evidence only.
"""
import base64,gzip,hashlib,io,json,re,shutil,tempfile,zlib
from pathlib import Path
import numpy as np

PRODUCT='native-d2-hourly-snow-proof-v1'
FIELDS={'snowConTotal','snowGspTotal','temp2','ww','rainTotal'}
MISSING=-2147483648
SCALE=.0004
TILE=64
TILE_LIMIT=256*1024
LEDGER_LIMIT=8*1024*1024
MARGIN=600_000

def compact_bytes(path,payload,level):
    # Match the existing per-field filename convention; deterministic mtime.
    raw=io.BytesIO()
    with gzip.GzipFile(filename=Path(path).name,mode='wb',fileobj=raw,compresslevel=level,mtime=0) as f:f.write(payload)
    return raw.getvalue()

def write_budgeted_field(path,packet):
    """Return measured, same-content compression savings for this staged field."""
    payload=json.dumps(packet,separators=(',',':')).encode()
    baseline=compact_bytes(path,payload,5);better=compact_bytes(path,payload,9 if packet.get('field')=='ww' else 7)
    best=better if len(better)<len(baseline) else baseline
    if gzip.decompress(best)!=payload or gzip.decompress(baseline)!=payload:raise ValueError('Lossless recompression failed')
    Path(path).write_bytes(best)
    return [Path(path).name,len(baseline),len(best),hashlib.sha256(best).hexdigest(),zlib.crc32(best)&0xffffffff]

def unpack(grid,frame,scales,hour):
    if grid.get('missing')!=-32768 or abs(grid.get('step',0)-.02)>1e-8:raise ValueError('Unexpected D2 grid')
    if 'snowWaterTotal' in frame or 'ptype' in frame:raise ValueError('New snow source requires meteorological parity review')
    required=FIELDS-({'ww'} if hour==0 else set())
    if not required<=frame.keys():raise ValueError('Incomplete original D2 snow inputs')
    n=grid['nx']*grid['ny'];out={}
    for key in required:
        scale=1 if key=='ww' else .1
        if scales.get(key,grid.get('scale'))!=scale:raise ValueError('Changed original scale')
        a=np.frombuffer(base64.b64decode(frame[key],validate=True),dtype='<i2').astype(np.int32)
        if a.size!=n:raise ValueError('Wrong source shape')
        out[key]=a
    return out

def exact_hour(previous,current):
    """0.1mm water and 0.1C endpoint T -> exact integer of 0.0004cm.

    This is the existing hourly_snow ratio, not a new warning threshold.
    The legacy code tolerates decreases of <=0.05mm, which is exactly zero
    at the native 0.1mm precision. Do not mix phases or cumulative runs.
    """
    def delta(k):
        a=previous[k];b=current[k]
        return np.where((a>=0)&(b>=0)&(b>=a),b-a,MISSING)
    a=delta('snowGspTotal');b=delta('snowConTotal');rain=delta('rainTotal');ww=current['ww'];t=current['temp2']
    water=np.where((a!=MISSING)&(b!=MISSING),a+b,np.where(rain==0,0,np.where(np.isin(ww,[70,71,72,73,74,75,77,85,86]),rain,MISSING)))
    ratio=np.clip(175-3*t,100,400)
    return np.where(water==0,0,np.where((water>0)&(t!=-32768),water*ratio,MISSING)).astype(np.int32)

class D2SnowLedger:
    def __init__(self,root,meta):
        if meta.get('model')!='ICON-D2' or meta.get('hours')!=list(range(49)):raise ValueError('Complete native D2 hourly horizon required')
        self.root=Path(root);self.meta=meta;self.next=0;self.previous=None;self.grid=None;self.temp=tempfile.TemporaryDirectory(prefix='weather-d2-snow-');self.values=None;self.comp=[]
    def close(self):
        self.previous=None
        if self.values is not None:self.values.flush();self.values=None
        self.temp.cleanup()
    def add(self,grid,hour,frame,scales):
        if hour!=self.next or (self.grid is not None and grid!=self.grid):raise ValueError('Noncontiguous D2 source')
        current=unpack(grid,frame,scales,hour)
        if self.grid is None:
            self.grid=dict(grid);self.values=np.memmap(Path(self.temp.name)/'hours.bin',dtype='<i4',mode='w+',shape=(48,grid['ny'],grid['nx']))
        if hour:self.values[hour-1]=exact_hour(self.previous,current).reshape(grid['ny'],grid['nx'])
        self.previous=current;self.next+=1
    def write(self,path,packet):
        record=write_budgeted_field(path,packet);self.comp.append(record)
    def finish(self):
        if self.next!=49:raise ValueError('Incomplete D2 ledger')
        source=self.meta.get('sourceGrid')
        if not isinstance(source,dict) or source.get('type')!='unstructured_grid' or source.get('mapping')!='nearest-cell-center' or not re.fullmatch(r'[0-9a-f]{32}',str(source.get('uuid',''))):raise ValueError('Missing source mapping provenance')
        if not self.comp or len({r[0] for r in self.comp})!=len(self.comp):raise ValueError('Missing compression audit')
        output=self.root/'snow-event';output.mkdir(exist_ok=False)
        total=0;largest=0;g=self.grid;tiles=0;tileInventory={}
        for y in range(0,g['ny'],TILE):
            for x in range(0,g['nx'],TILE):
                values=self.values[:,y:y+TILE,x:x+TILE]
                wide=np.max(values)>65534;dt='<u4' if wide else '<u2';sentinel=np.iinfo(dt).max
                if np.any((values<0)&(values!=MISSING)) or np.max(values)>=sentinel:raise ValueError('Out of range snow estimate')
                bits=np.where(values==MISSING,sentinel,values).astype(dt)
                key=f'{x//TILE}-{y//TILE}';packet=dict(schema=1,run=self.meta['run'],generated=self.meta['generated'],key=key,shape=list(bits.shape),encoding=dt,values=base64.b64encode(bits.tobytes()).decode())
                raw=gzip.compress(json.dumps(packet,separators=(',',':')).encode(),compresslevel=7,mtime=0)
                if len(raw)>TILE_LIMIT:raise ValueError('Optional D2 tile exceeds budget')
                (output/f'point-{key}.json.gz').write_bytes(raw);total+=len(raw);largest=max(largest,len(raw));tiles+=1;tileInventory[key]=[len(raw),hashlib.sha256(raw).hexdigest()]
        index=dict(schema=1,product=PRODUCT,sourceProduct='icon-d2-de',model='ICON-D2',run=self.meta['run'],sourceGenerated=self.meta['generated'],sourceGrid=source,unit='cm',scale=SCALE,hours=list(range(1,49)),tileSize=TILE,grid=g,missing='max unsigned integer',kind='model-estimate-not-observation',tiles=tileInventory)
        index_bytes=json.dumps(index,separators=(',',':')).encode();(output/'point-index.json').write_bytes(index_bytes);total+=len(index_bytes)
        saving=sum(row[1]-row[2] for row in self.comp)
        # The ZIP_STORED warning bundle may contain the same compressed bytes.
        # Final guard will verify it actually exists and bind it to this index.
        pointer=dict(schema=1,product=PRODUCT,path='snow-event/point-index.json',sourceProduct='icon-d2-de',sourceResolutionDegrees=.02,sourceMapGenerated=self.meta['generated'],hours=list(range(1,49)),tileSize=TILE,compressedBytes=total,indexSha256=hashlib.sha256(index_bytes).hexdigest(),compressionProof=self.comp)
        extra=len(json.dumps({'snowEventLedger':pointer},separators=(',',':')).encode())+2
        if total>LEDGER_LIMIT or 2*saving<total+extra+MARGIN:raise ValueError('No measured budget reserve for optional D2 snow evidence')
        self.meta['snowEventLedger']=pointer
        print('Optional D2 snow ledger',tiles,total,'max tile',largest,'map saved',saving,'pointer overhead',extra,flush=True)
