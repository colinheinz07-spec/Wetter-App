"""Native point packet, halo, units and missing-data regression checks."""
import base64
import gzip
import json
import runpy
import tempfile
from pathlib import Path

import numpy as np

m=runpy.run_path(str(Path(__file__).with_name('ingest-ruc-live.py')))
raw={'T_2M':np.array([272.15,276.15,278.15,280.15]),'TD_2M':np.array([270.15,273.15,275.15,277.15]),
     'U_10M':np.array([0,3,4,0]),'V_10M':np.array([0,4,0,0]),'PMSL':np.array([101300]*4),
     'RELHUM_2M':np.array([90,80,70,60]),'CLCT':np.array([100,20,10,0])}
fields=m['surface_fields'](raw)
fields['gust']=np.array([0,22,35,np.nan])
assert np.isclose(fields['temp2'][0],-1)
assert fields['wind'][0]==0 and fields['wind'][1]==18
assert fields['slp'][0]==1013
assert m['encode_field']('gust',fields['gust']).tolist()==[0,220,350,-32768]
lon=np.array([7.995,8.005,8.5,9.07]); lat=np.array([50.5,50.5,50.8,51.02])
run='2026-11-22T10:00:00+00:00';gen='2026-11-22T10:40:00+00:00'
gust={'run':'2026-11-22T09:00:00+00:00','valid':run,'intervalMinutes':60}
with tempfile.TemporaryDirectory() as out:
    manifest=m['build_snapshot'](out,lon,lat,fields,run,gen,gust)
    assert manifest['gridMapping']=='native-triangular-cells' and manifest['gust']==gust
    def unpack(key):
        with gzip.open(Path(out)/f'tile-{key}.json.gz','rt') as f: t=json.load(f)
        return t,np.frombuffer(base64.b64decode(t['lon']),dtype='<i4').tolist(),np.frombuffer(base64.b64decode(t['values']['temp2']),dtype='<i2').tolist()
    t1,l1,v1=unpack('7_50');t2,l2,v2=unpack('8_50')
    assert 799500 in l1 and 800500 in l1 and 799500 in l2 and 800500 in l2
    assert v1[l1.index(799500)]==-10 and v2[l2.index(800500)]==30
    assert t1['run']==run and t2['generated']==gen
print('PASS: native source cells, border halo, genuine zero, missing values, units and completed gust interval')

# DWD native 27 Dec 00Z..04Z +0 VMAX contained 525072 finite zeros on
# each cycle while preceding-run completed hourly maxima were positive.
assert m['gust_field'](np.zeros(4),np.array([0,18,14.4,0]),0) is None
mixed=m['gust_field'](np.array([0,0,5,7]),np.array([0,18,14.4,0]),0)
assert mixed[0]==0 and np.isnan(mixed[1]) and mixed[2]==18 and np.isclose(mixed[3],25.2)
assert np.allclose(m['gust_field'](np.array([0,4,7,1]),np.array([10,30,40,0]),1),[0,14.4,25.2,3.6])
assert m['gust_field'](np.array([np.nan,-1,100,100]),np.zeros(4),0) is None
assert np.array_equal(m['gust_field'](np.zeros(4),np.zeros(4),0),np.zeros(4))
print('PASS: exact existing mobile +0 placeholder guard; previous 60-minute maxima retain interval; valid genuine zeros and missing values stay distinct')


# Source replay: original DWD ICON-D2-RUC RH2, 02/03/04/05 UTC
# 2027-01-02. GRIB grid c6b12daa91ad64045b26c1b6452a2a20.
# First three values previously became missing, although the output
# precision represents them exactly as 100.0%. Retain missing/invalid.
original_rh = np.array([100.00028610229492, 100.0003890991211, 100.00024032592773, 99.99980545043945])
assert m['encode_field']('rh2',original_rh).tolist()==[1000]*4
assert m['encode_field']('rh2',np.array([np.nan,np.inf,-.01,0,50.04,99.99,100,100.049,100.051,101,3276.8])).tolist()==[-32768,-32768,-32768,0,500,1000,1000,1000,-32768,-32768,-32768]
# Other fields must not acquire RH-specific boundary handling.
assert m['encode_field']('cloud',np.array([100,100.0003])).tolist()==[1000,-32768]
print('PASS: original saturated RH values keep 100.0%; missing and invalid values remain missing.')
