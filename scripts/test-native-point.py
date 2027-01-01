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

# D2 12 UTC on 2027-01-01 has original hourly cumulative SNOW_GSP and
# SNOW_CON at all 49 leads. Ensure +1/+2 are retained, including in the quick
# location product, and preserve missing optional fields rather than zeroing.
due=runpy.run_path(str(Path(__file__).with_name('ingest-icon-points.py')))['optional_field_due']
for var in ('snow_gsp','snow_con'):
    assert all(due('icon-d2',var,h) for h in range(49))
    assert [h for h in range(49) if due('icon-eu',var,h)]==list(range(0,49,3))
assert not due('icon-d2','tmin_2m',0) and due('icon-d2','tmin_2m',1)
for model in ('ICON-D2','ICON-EU'):
    with tempfile.TemporaryDirectory() as root:
        grid=dict(west=7.,south=50.,step=.02,nx=2,ny=2,scale=.1,missing=-32768)
        writer=PointTiles['PointTiles'](root,model,'2027-01-01T12:00:00+00:00','generated',[0,1,2,3],quick=True)
        for h in range(4):
            packed={k:base64.b64encode(np.full(4,h,dtype='<i2').tobytes()).decode() for k in PointTiles['CORE']}
            # The real D2 point's original packed solid values: +1 ~0.006,
            # +2 1.636, +3 4.7402 mm, convective trace at +3.
            for k,raw in [('snowGspTotal',[0,0,16,47]),('snowConTotal',[0,0,0,0])]:
                if h==2 and k=='snowConTotal':continue # missing is not zero
                packed[k]=base64.b64encode(np.array([raw[h],-32768,raw[h],raw[h]],dtype='<i2').tobytes()).decode()
            writer.add(grid,h,packed,{'snowGspTotal':.1,'snowConTotal':.1})
        writer.finish()
        for d in (Path(root),Path(root,'quick')):
            m=json.loads((d/'point-index.json').read_text())
            with gzip.open(d/'point-0-0.json.gz','rt') as stream: packet=json.load(stream)
            has_swe=d==Path(root) or model=='ICON-D2'
            assert ('snowGspTotal' in m['frames']['2'])==has_swe
            assert 'snowConTotal' not in m['frames']['2']
            if has_swe:
                assert np.frombuffer(base64.b64decode(packet['frames']['2']['snowGspTotal']),dtype='<i2').tolist()==[16,-32768,16,16]
print('Original D2 hourly SWE cadence and exact quick/full missing-value semantics: OK')
