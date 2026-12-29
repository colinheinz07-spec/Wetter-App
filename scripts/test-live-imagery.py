"""Deterministic real HDF5/CRS/PNG regression tests; no network or publication."""
import base64, datetime as dt, hashlib, importlib.util, io, json, os, pathlib, tempfile
from unittest.mock import patch
import h5py
import numpy as np
from PIL import Image

spec=importlib.util.spec_from_file_location('imagery',pathlib.Path(__file__).with_name('ingest-live-imagery.py'))
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
def at(h,minute):return dt.datetime(2026,12,29,h,minute,tzinfo=dt.timezone.utc)
m.NOW=at(4,32)
def hdf(pixels, stamp='042500',gain=1.,offset=0.,nodata=255,undetect=0):
    out=io.BytesIO()
    with h5py.File(out,'w') as f:
        f.create_group('what').attrs.update(date='20261229',time=stamp)
        f.create_group('where').attrs.update(projdef='EPSG:4326',LL_lon=2.,LL_lat=45.,xsize=2,ysize=2,xscale=8.,yscale=6.)
        g=f.create_group('dataset1/data1');g.create_group('what').attrs.update(quantity='DBZH',nodata=nodata,undetect=undetect,gain=gain,offset=offset);g.create_dataset('data',data=np.array(pixels))
    return out.getvalue()
def radar(pixels,*,times=('0425','0420'),failure=False,**kw):
    b=hdf(pixels,**kw); calls=[]; listing=''.join(f'<a href="composite_dmax_20261229_{t}-hd5">x</a>' for t in times).encode()
    def get(u):
        calls.append(u)
        if u==m.DWD:return listing
        if failure:raise OSError('fixture failure')
        return b
    return get,calls
def png(rec):return np.array(Image.open(io.BytesIO(base64.b64decode(rec['png']))))
def rec(key,t):
    bounds,size={'reflectivity':([2.,45.,18.,57.],(800,600)),'satellite':([-25.,34.,42.,71.],(1000,600))}[key]
    out=io.BytesIO();Image.new('RGBA',size).save(out,'PNG')
    return m.image_record(out.getvalue(),t,bounds,'fixture')
# Monotonic source checks and real ODIM decoding.
for stamps,expected in [(('0425','0420'),'no_newer'),(('0420',),'no_newer'),(('0300',),'source_no_recent')]:
    get,calls=radar([[0,0],[0,0]],times=stamps)
    with patch.object(m,'get',get):assert m.reflectivity(at(4,25))==(expected,None) and len(calls)==1
get,calls=radar([[0,0],[0,0]],failure=True)
with patch.object(m,'get',get):assert m.reflectivity(at(4,20))==('source_error',None) and len(calls)==2
for pixels,kw in [([[255,255],[255,255]],{}),([[np.nan,255],[255,np.nan]],{}),([[60,60],[60,60]],{'gain':0}),([[0,0],[0,0]],{'nodata':0}),([[60,60],[60,60]],{'stamp':'042000'})]:
    get,calls=radar(pixels,times=('0425',),**kw)
    with patch.object(m,'get',get):assert m.reflectivity(at(4,20))==('source_error',None)
get,calls=radar([[0,0],[0,0]])
with patch.object(m,'get',get):
    state,v=m.reflectivity(at(4,20));assert state=='new' and m.verified_record_time('reflectivity',v)==at(4,25) and not np.any(png(v)[:,:,3])
get,calls=radar([[255,0],[60,5]])
with patch.object(m,'get',get):
    state,v=m.reflectivity(at(4,20));a=png(v);assert state=='new' and a.shape==(600,800,4);assert np.all(a[450,100]==[100,0,170,235]);assert np.all(a[450,600]==[154,203,255,235]);assert a[100,100,3]==a[100,600,3]==0
# Same-time recovery is allowed only if the previous PNG/georef is invalid.
r=rec('reflectivity',at(4,25));s=rec('satellite',at(4,20))
assert m.verified_record_time('reflectivity',r)==at(4,25)
for bad in [{**r,'png':'bad'},{**r,'bounds':[0,0,1,1]},{**r,'time':'2026-12-29T04:35:00Z'},{**r,'png':s['png']}]:assert m.verified_record_time('reflectivity',bad) is None
orig=os.getcwd()
try:
    with tempfile.TemporaryDirectory() as d:
        os.chdir(d);p=pathlib.Path('data/live-imagery.json');p.parent.mkdir();old={'schema':1,'products':{'reflectivity':{**r,'png':'bad'},'satellite':s}};p.write_text(json.dumps(old))
        def fix(previous):assert previous is None;return 'new',r
        with patch.object(m,'reflectivity',fix),patch.object(m,'satellite',lambda previous:('no_newer',None)):
            m.main();assert json.loads(p.read_text())['products']['reflectivity']==r
        before=p.read_bytes();meta=p.with_name('live-imagery.meta.json');before_meta=meta.read_bytes();decoded=json.loads(before_meta)
        assert decoded['payloadSha256']==hashlib.sha256(before).hexdigest()
        assert decoded['products']['reflectivity']['time']==r['time'] and decoded['products']['satellite']['time']==s['time']
        assert decoded['products']['reflectivity']['pngSha256']==hashlib.sha256(base64.b64decode(r['png'])).hexdigest()
        with patch.object(m,'reflectivity',lambda previous:('new',rec('reflectivity',at(4,20)))),patch.object(m,'satellite',lambda previous:('no_newer',None)):
            m.main();assert p.read_bytes()==before and meta.read_bytes()==before_meta
        m.NOW=at(8,0)
        with patch.object(m,'reflectivity',lambda previous:('source_no_recent',None)),patch.object(m,'satellite',lambda previous:('source_no_recent',None)):
            try:m.main();raise AssertionError('stale must fail')
            except RuntimeError:assert p.read_bytes()==before and meta.read_bytes()==before_meta
finally:os.chdir(orig)
# WMS metadata, real PNG, no equal binary redownload.
m.NOW=at(4,32)
def wms(time):
    caps=f'<WMS><Layer><Name>mtg_fd:rgb_geocolour</Name><Dimension name="time">{time.isoformat().replace("+00:00","Z")}</Dimension></Layer></WMS>'.encode(); calls=[]
    def get(u):calls.append(u);return caps if 'GetCapabilities' in u else base64.b64decode(s['png'])
    return get,calls
get,calls=wms(at(4,20))
with patch.object(m,'get',get):assert m.satellite(at(4,20))==('no_newer',None) and len(calls)==1
get,calls=wms(at(4,25))
with patch.object(m,'get',get):
    state,v=m.satellite(at(4,20));assert state=='new' and m.verified_record_time('satellite',v)==at(4,25) and len(calls)==2
print('PASS: real ODIM/HDF5/CRS/PNG, timestamp match, masks, extremes, invalid prior recovery, monotonic independent publication, stale preservation, WMS')
