"""Network-independent tests of ICON v1 inventory and grid invariants."""
from pathlib import Path
import runpy
import numpy as np

a=runpy.run_path(str(Path(__file__).with_name('icon-v1.py')))
stamp='2026120418'
seen=[]
def download(url):
    seen.append(url)
    return b'<a href="PT000H00M.grib2"><a href="PT000H15M.grib2"><a href="PT001H00M.grib2"><a href="../PT004H00M.grib2">'
assert set(a['inventory'](download,'icon-d2','tot_prec',stamp))=={0,1}
assert seen[-1].endswith('/p/TOT_PREC/r/2026-12-04T18%3A00/s/')
assert set(a['inventory'](download,'icon-eu','t',stamp,850))=={0,1}
assert seen[-1].endswith('/p/T/lvt1/100/lv1/85000/r/2026-12-04T18%3A00/s/')

G=a['Grid']
env=G.__init__.__globals__
uid='1'*32
pts=np.array([50,50,50.02,50.02])
lon=np.array([8,8.02,8,8.02])
calls=[]
def stub(_blob, stamp,hour,interval=None,coordinate=None,**kwargs):
    calls.append((stamp,hour,kwargs))
    if coordinate=='clat': return uid,pts.copy()
    if coordinate=='clon': return uid,lon.copy()
    return uid,np.array([2.,3.,5.,np.nan])
env['decoded']=stub
grid=G(download,'icon-d2',stamp,np.array([8.002,8.018,8.1]),np.array([50.002,50.018]))
result=grid.sample(b'fixture',stamp,1,accumulated=True)
np.testing.assert_equal(result,np.array([[2,3,np.nan],[5,np.nan,np.nan]]))
assert calls[-1]==(stamp,1,{'wind':False,'accumulated':True,'level':None})
assert not grid.idx.flags.writeable and not grid.mask.flags.writeable
assert grid.metadata()['uuid']==uid
env['decoded']=lambda *args,**kwargs:('2'*32,np.zeros(4))
try:
    grid.sample(b'wrong uuid',stamp,0)
except ValueError as exc:
    assert 'horizontal grid' in str(exc)
else:
    raise AssertionError('Did not reject wrong source grid')
print('PASS: v1 URL, hourly cadence, pressure level path, nearest cell, mask, no fill, UUID rejection')
