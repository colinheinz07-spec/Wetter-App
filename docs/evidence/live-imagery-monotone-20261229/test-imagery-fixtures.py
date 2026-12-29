"""Offline controlled transport/decoder tests. Python3+NumPy+Pillow; HDF5/CRS are fixture doubles."""
import base64, datetime as dt, io, json, pathlib, sys, types
from unittest.mock import patch
import numpy as np
from PIL import Image

class Group(dict):
    def __init__(self, attrs=None, **children):
        super().__init__(children); self.attrs=attrs or {}

class File(Group):
    def __enter__(self):return self
    def __exit__(self,*args):return False

def radar_file(pixels):
    return File(where=Group(dict(projdef='EPSG:4326',LL_lon=2.,LL_lat=45.,xsize=2,ysize=2,xscale=8.,yscale=6.)),
        dataset1=Group(data1=Group(what=Group(dict(quantity='DBZH',nodata=255,undetect=0,gain=1.,offset=0.)), data=np.array(pixels,dtype=float))))
class Identity:
    def transform(self,x,y):return x,y

def module(source):
    fake_h5=types.SimpleNamespace(File=lambda *x:radar_file([[0,0],[0,0]]))
    fake_crs=types.SimpleNamespace(CRS=types.SimpleNamespace(from_user_input=lambda x:x),Transformer=types.SimpleNamespace(from_crs=lambda *a,**k:Identity()))
    m=types.ModuleType('fixture_imagery')
    with patch.dict(sys.modules,{'h5py':fake_h5,'pyproj':fake_crs}):
        exec(compile(source,'fixture_imagery.py','exec'),m.__dict__)
    m.NOW=dt.datetime(2026,12,29,3,40,tzinfo=dt.timezone.utc)
    return m

count=0
def check(value,why):
    global count
    assert value,why
    count+=1

def radar(m,times,pixels,fail=False):
    listing=''.join(f'<a href="composite_dmax_20261229_{t}-hd5">x</a>' for t in times).encode()
    calls=[]
    def get(url):
        calls.append(url)
        if url==m.DWD:return listing
        if fail:raise RuntimeError('fixture upstream failure')
        return b'fixture'
    m.get=get
    m.h5py.File=lambda *x:radar_file(pixels)
    return calls

def sat(m,time,valid=True):
    caps=f'<WMS><Layer><Name>mtg_fd:rgb_geocolour</Name><Dimension name="time">{time}</Dimension></Layer></WMS>'.encode()
    buf=io.BytesIO();Image.new('RGBA',(1000,600)).save(buf,'PNG')
    calls=[]
    def get(url):
        calls.append(url)
        return caps if 'GetCapabilities' in url else buf.getvalue() if valid else b'broken'
    m.get=get
    return calls

class FakePath:
    def __init__(self,value,files):
        self.value=value;self.files=files
    def exists(self):return self.value in self.files
    def read_text(self):return self.files[self.value]
    def with_suffix(self,suffix):return FakePath(self.value+suffix,self.files)
    def write_text(self,text):self.files[self.value]=text
    def replace(self,out):self.files[out.value]=self.files.pop(self.value)

def test(base,candidate):
    global count
    b=module(base);c=module(candidate)
    at=lambda h,m:dt.datetime(2026,12,29,h,m,tzinfo=dt.timezone.utc)
    prior=at(3,30)
    calls=radar(b,['0330'],[[0,0],[0,0]])
    check(b.reflectivity()['time']==prior.isoformat() and len(calls)==2,'baseline re-downloads equal DMAX')
    calls=radar(c,['0330','0325'],[[0,0],[0,0]])
    check(c.reflectivity(prior)==('no_newer',None) and len(calls)==1,'equal/older DMAX metadata no binary')
    calls=radar(c,['0325'],[[0,0],[0,0]])
    check(c.reflectivity(prior)==('no_newer',None) and len(calls)==1,'older-only no binary')
    calls=radar(c,['0230'],[[0,0],[0,0]])
    check(c.reflectivity(prior)==('source_no_recent',None) and len(calls)==1,'stale source distinguished')
    calls=radar(c,['0335','0330','0325'],[[0,0],[0,0]],True)
    check(c.reflectivity(prior)==('source_error',None) and len(calls)==2,'new failed does not re-download old')
    calls=radar(b,['0335'],[[255,255],[255,255]])
    check(b.reflectivity() is not None,'baseline accepts all nodata')
    calls=radar(c,['0335'],[[255,255],[255,255]])
    check(c.reflectivity(prior)==('source_error',None),'all nodata rejected')
    calls=radar(c,['0335'],[[float('nan'),255],[255,float('nan')]])
    check(c.reflectivity(prior)==('source_error',None),'nan and nodata rejected')
    calls=radar(c,['0335'],[[0,0],[0,0]])
    state,img=c.reflectivity(prior)
    check(state=='new' and img['time']==at(3,35).isoformat(),'all undetect is actual observed clear')
    def array(img):return np.array(Image.open(io.BytesIO(base64.b64decode(img['png']))))
    check(np.max(array(img)[:,:,3])==0,'undetect transparent')
    calls=radar(c,['0335'],[[255,0],[60,5]])
    state,img=c.reflectivity(prior);a=array(img)
    check(state=='new' and np.any(np.all(a==[100,0,170,235],axis=2)),'legitimate >=60 dBZ extreme retained')
    check(np.any(a[:,:,3]==0) and np.any(a[:,:,3]==235),'mixed data/nodata renders only valid echo')
    calls=sat(b,'2026-12-29T03:30:00Z')
    check(b.satellite()['time']==prior.isoformat() and len(calls)==2,'baseline redownloads equal satellite')
    calls=sat(c,'2026-12-29T03:30:00Z')
    check(c.satellite(prior)==('no_newer',None) and len(calls)==1,'equal satellite skips GetMap')
    calls=sat(c,'2026-12-29T03:25:00Z')
    check(c.satellite(prior)==('no_newer',None) and len(calls)==1,'older satellite skips GetMap')
    calls=sat(c,'2026-12-29T03:35:00Z')
    state,img=c.satellite(prior)
    check(state=='new' and img['time']==at(3,35).isoformat() and len(calls)==2,'new satellite verified PNG')
    calls=sat(c,'2026-12-29T03:35:00Z',False)
    try:c.satellite(prior);check(False,'invalid PNG must fail')
    except ValueError:check(True,'invalid PNG rejected')
    old=lambda time:{'time':time.isoformat(),'source':'fixture','bounds':[0,0,1,1],'png':'fixture'}
    p={'schema':1,'products':{'reflectivity':old(at(2,25)),'satellite':old(prior)}}
    files={'data/live-imagery.json':json.dumps(p)};c.Path=lambda value:FakePath(value,files)
    def source_error(t):raise RuntimeError('fixture source error')
    c.reflectivity=source_error;c.satellite=lambda t:('no_newer',None)
    before=files.copy(); c.main()
    check(files==before,'stale DMAX retained actual time; no write on failure/equal')
    c.satellite=lambda t:('new',old(at(3,35)));c.main()
    data=json.loads(files['data/live-imagery.json'])
    check(data['products']['reflectivity']==p['products']['reflectivity'],'stale radar survives new satellite')
    check(data['products']['satellite']['time']==at(3,35).isoformat(),'new satellite applied independently')
    c.reflectivity=lambda t:('new',old(at(2,20)));c.satellite=lambda t:('no_newer',None)
    before=files.copy();c.main();check(files==before,'final monotone guard rejects regressed result')
    c.NOW=at(7,0); before=files.copy();c.reflectivity=source_error;c.satellite=source_error
    try:c.main();check(False,'both stale should fail')
    except RuntimeError:check(files==before,'both stale fails visibly and preserves previous snapshot')
    check(c.record_time({'time':44}) is None,'malformed time cannot crash')
    check(c.record_time({'time':'2026-12-29T08:00:00Z'}) is None,'future prior time invalid')
    print(f'{count} controlled assertions passed; no network or disk writes by fixtures.')

if __name__=='__main__':
    test(pathlib.Path(sys.argv[1]).read_text(),pathlib.Path(sys.argv[2]).read_text())
