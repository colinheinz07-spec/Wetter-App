import base64
import gzip
import json
from pathlib import Path
import runpy
import tempfile
import numpy as np

PointTiles = runpy.run_path(str(Path(__file__).with_name('native-point.py')))
with tempfile.TemporaryDirectory() as root:
    grid=dict(west=7.,south=50.,step=.02,nx=10,ny=9,scale=.1,missing=-32768)
    writer=PointTiles['PointTiles'](root,'ICON-D2','run','generated',[0,1],size=8)
    raw=np.arange(90,dtype='<i2').reshape(9,10)
    for h in (0,1):
        packed={k:base64.b64encode((raw+h).tobytes()).decode() for k in PointTiles['CORE']}
        writer.add(grid,h,packed,{})
    writer.finish()
    m=json.loads(Path(root,'point-index.json').read_text())
    assert m['grid']==grid and m['hours']==[0,1]
    with gzip.open(Path(root,'point-1-1.json.gz'),'rt') as stream: packet=json.load(stream)
    assert packet['key']=='1-1'
    assert np.frombuffer(base64.b64decode(packet['frames']['1']['temp2']),dtype='<i2').tolist()==[89,90]
print('Native tile edge geometry and exact packed field values: OK')

# Long-range precipitation phase uses existing original lower-profile evidence;
# absent fields are never manufactured and unrelated expert winds/high levels
# remain filtered after the existing horizon. Same-run static orography stays
# published only at +0, no duplication at the lead.
with tempfile.TemporaryDirectory() as root:
    grid=dict(west=7.,south=50.,step=.02,nx=10,ny=9,scale=.1,missing=-32768)
    writer=PointTiles['PointTiles'](root,'IFS','run','generated',[0,36,42,240],size=8,profile_horizon=36)
    raw=np.arange(90,dtype='<i2').reshape(9,10)
    phase=PointTiles['PHASE_PROFILE']
    fields=phase|{'t500','z500','u925','v850','orog','ps','u100'}
    for h in (0,36,42,240):
        keys=PointTiles['CORE']|fields
        if h:keys-= {'orog'}
        if h==240:keys-={'t975'}
        packed={k:base64.b64encode((raw+h).tobytes()).decode() for k in keys}
        writer.add(grid,h,packed,{})
    writer.finish()
    m=json.loads(Path(root,'point-index.json').read_text())
    assert fields<=set(m['frames']['0']) and (fields-{'orog'})<=set(m['frames']['36'])
    assert phase<=set(m['frames']['42'])
    assert not {'orog','t500','z500','u925','v850'}&set(m['frames']['42'])
    assert 'u100' in m['frames']['42'] and 'ps' in m['frames']['42']
    assert set(m['frames']['240'])&phase==phase-{'t975'}
    with gzip.open(Path(root,'point-1-1.json.gz'),'rt') as stream: packet=json.load(stream)
    assert np.frombuffer(base64.b64decode(packet['frames']['240']['t925']),dtype='<i2').tolist()==[328,329]
    assert 't975' not in packet['frames']['240'] and 't500' not in packet['frames']['240']
print('Lower-profile evidence exact at +240 h, static field and old expert horizon preserved: OK')

# Protect near-cap ICON snapshots and the existing short-range WW/SWE route.
with tempfile.TemporaryDirectory() as root:
    grid=dict(west=7.,south=50.,step=.02,nx=8,ny=8,scale=.1,missing=-32768)
    writer=PointTiles['PointTiles'](root,'ICON-EU','run','generated',[0,42],size=8,profile_horizon=36)
    vals=np.arange(64,dtype='<i2').reshape(8,8)
    fields=PointTiles['CORE']|PointTiles['PHASE_PROFILE']|{'ww','snowGspTotal','snowConTotal'}
    for h in (0,42):writer.add(grid,h,{k:base64.b64encode(vals.tobytes()).decode() for k in fields},{})
    writer.finish();m=json.loads(Path(root,'point-index.json').read_text())
    assert PointTiles['PHASE_PROFILE']<=set(m['frames']['0'])
    assert not PointTiles['PHASE_PROFILE']&set(m['frames']['42'])
    assert {'ww','snowGspTotal','snowConTotal'}<=set(m['frames']['42'])
print('ICON-WW/SWE route and near-cap publication payload unchanged: OK')
