"""Codec/wire-format fixture; never publishes or asserts weather validity."""
import base64
import datetime as dt
import gzip
import json
from pathlib import Path
import runpy
import struct
import tempfile

api=runpy.run_path(str(Path(__file__).with_name('archive-point-qa.py')))
sample,merge=api['sample'],api['archive_packet']
now=dt.datetime(2026,12,3,7,tzinfo=dt.timezone.utc)
run='2026-12-03T03:00:00+00:00'
generated='2026-12-03T03:35:00+00:00'
sample.__globals__['STATIONS']={'10908':['Feldberg/Schwarzwald',8.01,47.87]}
base=dict(schema=3,model='ICON-D2',run=run,generated=generated,hours=[0,1,2],tileSize=4,
          grid=dict(west=8.,south=47.86,nx=2,ny=2,step=.01,missing=-32768),
          scales={'temp2':.1,'snowdepth':.1},
          frames={'1':['temp2','snowdepth'],'2':['temp2','snowdepth']})
encode=lambda *v:base64.b64encode(struct.pack('<'+'h'*len(v),*v)).decode()
p=dict(schema=3,run=run,generated=generated,key='0-0',frames={
 '1':{'temp2':encode(1,2,3,-21),'snowdepth':encode(1,2,3,0)},
 '2':{'temp2':encode(1,2,3,-32768),'snowdepth':encode(1,2,3,132)},
})
with tempfile.TemporaryDirectory() as work:
    d=Path(work)
    (d/'point-index.json').write_text(json.dumps(base))
    def write():
        (d/'point-0-0.json.gz').write_bytes(gzip.compress(json.dumps(p).encode()))
    write()
    model,row=sample(d,now)
    assert row['leads']==[1,2]
    assert row['sites']['10908']['grid']==(8.01,47.87)
    assert row['sites']['10908']['values']['temp2']==[-2.1,None]
    assert row['sites']['10908']['values']['snowdepth']==[0,13.2]
    assert row['sites']['10908']['values']['visibility']==[None,None]
    assert row['capturedAt']==now.isoformat()
    original=p['generated'];p['generated']='2026-12-03T03:36:00+00:00';write()
    try:sample(d,now)
    except ValueError as exc:assert 'another snapshot' in str(exc)
    else:raise AssertionError('Mismatched tile accepted')
    p['generated']=original;write()
    try:sample(d,now-dt.timedelta(days=1))
    except ValueError:pass
    else:raise AssertionError('Future source generation accepted')
old=json.loads(gzip.decompress(merge(model,row,None,now)))
prev_capture=now-dt.timedelta(minutes=1)
old['snapshots'][0]['capturedAt']=prev_capture.isoformat()
bounded=json.loads(gzip.decompress(merge(model,row,old,now)))
assert len(bounded['snapshots'])==1 and bounded['snapshots'][0]['capturedAt']==prev_capture.isoformat()
age_15d=now-dt.timedelta(days=15)
old['snapshots']=[dict(row,run=age_15d.isoformat(),generated=age_15d.isoformat(),capturedAt=age_15d.isoformat())]
assert len(json.loads(gzip.decompress(merge(model,row,old,now)))['snapshots'])==1
versions=[]
for i in range(120):
    historical=now-dt.timedelta(hours=i+4)
    versions.append(dict(row,run=historical.isoformat(),generated=historical.isoformat(),capturedAt=historical.isoformat()))
old['snapshots']=versions
large=merge(model,row,old,now)
assert len(large)<=2*1024*1024 and len(json.loads(gzip.decompress(large))['snapshots'])==112
print('PASS: point layout, missing and actual zero encoding, mixed-run rejection, UTC order, dedup and retention limits')
