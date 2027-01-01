"""Contract checks and optional replay of a complete, immutable operational snapshot."""
from pathlib import Path
import argparse
import base64
import gzip
import json
import runpy
import struct
import subprocess
import tempfile

here = Path(__file__).parent
native = runpy.run_path(str(here / 'ingest-native-maps.py'))
step_hours = native['GFS_DE_EXTENDED_HOURS']
required = native['CORE']
Maps = native['Maps']
check_size = runpy.run_path(str(here / 'check-native-snapshot-size.py'))['check_size']
assert step_hours == tuple(range(0, 385, 3))
assert set(step_hours) <= set(native['germany_hours']('gfs'))
assert not set(step_hours) <= set(range(0, 241, 6))
assert required <= native['GFS_DE_EXTENDED_FIELDS']
with tempfile.TemporaryDirectory() as d:
    root = Path(d)
    m = Maps(root, 'GFS', '2026-12-03T00:00:00Z', native['germany_hours']('gfs'),
             points=False, extended_points=True)
    t = m.extended_points
    assert t.output == root/'extended' and t.meta['hours'] == list(step_hours)
    assert t.meta['tileSize'] == 12 and t.required == required
    try:
        Maps(root, 'GFS', t.meta['run'], [0, 3], points=False, extended_points=True)
        raise AssertionError('short import declared complete')
    except ValueError as e:
        assert '+384' in str(e)
    (root/'extended'/'example.json').write_text('{}')
    assert check_size(root, limit=3) == 2  # Nested products count against the same budget.
    (root/'extended'/'example.json').unlink()

# Original NOAA AWS global GRIB2 records on 31 Dec 2026: the four
# instantaneous phase fields and their same-name interval-average records.
# They are immutable source bytes, not invented weather or a forecast score.
import hashlib
import eccodes as ec
import numpy as np
from unittest.mock import patch
gfs=runpy.run_path(str(here/'ingest-gfs.py'))
fixture=here/'fixtures/noaa-gfs-phase-original-20261231.grib2.gz'
raw=gzip.decompress(fixture.read_bytes())
expected=json.loads(gzip.decompress((here/'fixtures/noaa-gfs-phase-original-20261231-expected.json.gz').read_bytes()))
assert hashlib.sha256(raw).hexdigest()==expected['rawSHA256']=='dd30e79297651f0b47f3fb1f774c7a9e8c357b7183f7982376bc14e152f93329'
grid=expected['grid']; ns=gfs['collect_phase_record'].__globals__
ns.update(X=grid['west']+grid['step']*np.arange(grid['nx']),Y=grid['south']+grid['step']*np.arange(grid['ny']),GRID=grid,NATIVE_STEP=.25)
groups={}; actual_record_hashes=[]
with tempfile.TemporaryFile() as f:
    f.write(raw);f.seek(0)
    while True:
        g=ec.codes_grib_new_from_file(f)
        if g is None:break
        try:
            assert ec.codes_get_long(g,'dataDate')==20261231
            run=ec.codes_get_long(g,'dataTime')//100;h=ec.codes_get_long(g,'endStep')
            key=f'{run:02d}-{h:03d}';record=ec.codes_get_message(g)
            actual_record_hashes.append(hashlib.sha256(record).hexdigest());groups.setdefault(key,[]).append(record)
        finally:ec.codes_release(g)
assert actual_record_hashes==[r['sha256'] for r in expected['records']]
assert set(groups)==set(expected['expected'])
for key,records in groups.items():
    assert len(records)==8
    for order in (records,list(reversed(records))):
        types={}
        for raw_record in order:
            g=ec.codes_new_from_message(raw_record)
            try:
                assert gfs['collect_phase_record'](g,types,int(key[-3:]))
            finally:ec.codes_release(g)
        actual=gfs['instantaneous_ptype'](types)
        assert actual.astype('<i2').tobytes()==base64.b64decode(expected['expected'][key]['instant'])
        original=np.frombuffer(base64.b64decode(expected['expected'][key]['average']),'<i2').reshape(grid['ny'],grid['nx'])
        assert (actual!=original).sum()==expected['expected'][key]['differences']
    # Canonical record order from the original source index: the backwards
    # compatibility value is byte-identical to the old published average.
    # The separately named instantaneous result remains order invariant.
    legacy={};types={};shape=None
    for raw_record in records:
        g=ec.codes_new_from_message(raw_record)
        try:
            hit,sample=gfs['collect_legacy_phase'](g,ec.codes_get(g,'name').lower(),ec.codes_get_long(g,'typeOfFirstFixedSurface'),legacy)
            assert hit and sample is not None
            shape=sample;gfs['collect_phase_record'](g,types,int(key[-3:]),sample)
        finally:ec.codes_release(g)
    assert gfs['legacy_ptype'](legacy,shape).astype('<i2').tobytes()==base64.b64decode(expected['expected'][key]['average'])
    assert gfs['instantaneous_ptype'](types).astype('<i2').tobytes()==base64.b64decode(expected['expected'][key]['instant'])
    # Drop an instantaneous category; an average record cannot backfill it.
    types={}
    for raw_record in records:
        g=ec.codes_new_from_message(raw_record)
        try:
            if ec.codes_get_long(g,'parameterNumber')==193 and ec.codes_get(g,'stepType')=='instant':continue
            gfs['collect_phase_record'](g,types,int(key[-3:]))
        finally:ec.codes_release(g)
    assert gfs['instantaneous_ptype'](types) is None
# The exact earlier GFS freeze witness had a phase 3 average, but instant 0
# at both ends at native cell 14.5E/48.5N. No quantitative endpoint proof.
i=round((48.5-grid['south'])/grid['step'])*grid['nx']+round((14.5-grid['west'])/grid['step'])
for key in ('06-040','06-041'):
    assert np.frombuffer(base64.b64decode(expected['expected'][key]['instant']),'<i2')[i]==0
    assert np.frombuffer(base64.b64decode(expected['expected'][key]['average']),'<i2')[i]==3
a=np.array([0,1,1,0,np.nan]);rain={1:a.copy(),5:np.array([0,0,1,0,0]),8:np.array([0,0,0,0,0]),3:np.array([0,0,0,1,0])}
np.testing.assert_equal(gfs['instantaneous_ptype'](rain),[0,1,7,3,np.nan])
# Conflicting instantaneous duplicate is unknown for the affected cell.
rec=groups['12-006'][0];g=ec.codes_new_from_message(rec)
try:
    types={};current=np.array([1.,0.])
    with patch.dict(ns,{'sample':lambda _:current}):
        gfs['collect_phase_record'](g,types,6)
        current=np.array([0.,0.]);gfs['collect_phase_record'](g,types,6)
    assert np.isnan(types[5][0]) and types[5][1]==0
finally:ec.codes_release(g)
with tempfile.TemporaryDirectory() as d:
    writer=Maps(Path(d),'GFS','2026-12-31T12:00:00+00:00',native['germany_hours']('gfs'),points=True,extended_points=True)
    writer.set_gfs_phase_basis(gfs['GFS_PHASE_BASIS'])
    assert writer.meta['ptypeBasis']==writer.points.meta['ptypeBasis']==writer.extended_points.meta['ptypeBasis']=='gfs-category-legacy-unbound-v0'
    try:writer.set_gfs_phase_basis('average')
    except ValueError:pass
    else:raise AssertionError('unverified phase semantics accepted')
with tempfile.TemporaryDirectory() as d:
    writer=Maps(Path(d),'GFS','2026-12-31T12:00:00Z',[6,7],points=True)
    writer.set_gfs_phase_basis(gfs['GFS_PHASE_BASIS'])
    tiny=dict(west=14.5,south=48.5,step=.25,nx=2,ny=1,scale=.1,missing=-32768)
    pack=lambda a:base64.b64encode(np.array(a,dtype='<i2').tobytes()).decode()
    base={k:pack([10,20]) for k in required}
    writer.add(tiny,6,{**base,'ptype':pack([3,-32768])},{'ptype':1})
    writer.add(tiny,7,base,{'ptype':1})
    writer.finish()
    for path in ('index.json','point-index.json'):
        m=json.loads((Path(d)/path).read_text())
        assert m['ptypeBasis']==gfs['GFS_PHASE_BASIS']
        assert 'ptype' in m['frames']['6'] and 'ptype' not in m['frames']['7']
    packet=json.loads(gzip.decompress((Path(d)/'6-ptype.json.gz').read_bytes()))
    assert np.frombuffer(base64.b64decode(packet['values']),'<i2').tolist()==[3,-32768]
    assert not (Path(d)/'7-ptype.json.gz').exists()
    assert (Path(d)/'7-temp2.json.gz').exists()
print('PASS: 24 exact NOAA GRIB records across three leads; instantaneous phase invariant to record order, missing/duplicate evidence stays unknown, native and point provenance bound')

# Additional exact NOAA original fields: instantaneous percent frozen, rate,
# and separately supported categorical interval flags. No mass inference.
proof=json.loads(gzip.decompress((here/'fixtures/noaa-gfs-phase-support-original-20270101-expected.json.gz').read_bytes()))
source_raw=gzip.decompress((here/'fixtures/noaa-gfs-phase-support-original-20270101.grib2.gz').read_bytes())
assert hashlib.sha256(source_raw).hexdigest()==proof['rawSHA256']
records=[]
with tempfile.TemporaryFile() as f:
    f.write(source_raw);f.seek(0)
    while True:
        msg=ec.codes_grib_new_from_file(f)
        if msg is None:break
        try:
            assert ec.codes_get_long(msg,'dataDate')==20270101 and ec.codes_get_long(msg,'dataTime')==0 and ec.codes_get_long(msg,'endStep')==13
            records.append(ec.codes_get_message(msg))
        finally:ec.codes_release(msg)
assert [hashlib.sha256(x).hexdigest() for x in records]==[r['sha'] for r in proof['records']]
for order in (records,list(reversed(records))):
    avg={};extras={};instant={}
    for value in order:
        msg=ec.codes_new_from_message(value)
        try:
            if not gfs['collect_phase_support_record'](msg,avg,extras,13):gfs['collect_phase_record'](msg,instant,13)
        finally:ec.codes_release(msg)
    pair,flags=gfs['interval_phase_support'](avg,13);assert pair==proof['window']
    fields={'ptype':gfs['instantaneous_ptype'](instant),'gfsIntervalFlags':flags,**extras}
    assert {k:gfs['pack'](v,gfs['SCALES'][k]) for k,v in fields.items()}==proof['expected']
    assert np.isnan(extras['gfsFrozenPercent']).any() # invalid/sentinel raw percent stays missing
    # An averaged category absent from its original statistical window cannot
    # silently reuse a different window or an instantaneous record.
    del avg[pair[0]][195]
    assert gfs['interval_phase_support'](avg,13)==(None,None)
# The old wire field is reproduced with exact original record order, not
# substituted with the instantaneous values. The test oracle derives the
# old categorical field independently from original native average bits.
legacy={};shape=None
for value in records:
    msg=ec.codes_new_from_message(value)
    try:
        hit,sample=gfs['collect_legacy_phase'](msg,ec.codes_get(msg,'name').lower(),ec.codes_get_long(msg,'typeOfFirstFixedSurface'),legacy)
        if hit:shape=sample
    finally:ec.codes_release(msg)
flags=np.frombuffer(base64.b64decode(proof['expected']['gfsIntervalFlags']),dtype='<i2').reshape(proof['grid']['ny'],proof['grid']['nx'])
old=np.zeros_like(flags);old[(flags&1)>0]=1;old[(flags&8)>0]=5;old[(flags&4)>0]=8;old[(flags&2)>0]=3;old[((flags&9)==9)&(old==5)]=7
np.testing.assert_equal(gfs['legacy_ptype'](legacy,shape),old)
wire={**proof['expected'],'gfsInstantPtype':proof['expected']['ptype'],'ptype':gfs['pack'](old,1)}
with tempfile.TemporaryDirectory() as d:
    writer=Maps(Path(d),'GFS',proof['run'],[13],points=True)
    writer.set_gfs_phase_basis(gfs['GFS_PHASE_BASIS'])
    grid=proof['grid'];base={k:proof['expected']['gfsPrecipRate'] for k in required}
    # Synthetic packet-transport core fields are not a meteorological replay.
    # The four phase fields are exact actual source bytes verified above.
    writer.add(grid,13,{**base,**wire},{'ptype':1,'gfsInstantPtype':1,'gfsIntervalFlags':1,'gfsFrozenPercent':.1,'gfsPrecipRate':.1})
    writer.set_gfs_phase_support(gfs['phase_support_meta'],{13:proof['window']});writer.finish()
    m=json.load(open(Path(d)/'index.json'));point=json.load(open(Path(d)/'point-index.json'))
    assert m['gfsPhaseSupport']==point['gfsPhaseSupport']
    assert m['gfsPhaseSupport']['run']==m['run'] and m['gfsPhaseSupport']['generated']==m['generated']
    assert m['gfsPhaseSupport']['intervalFlags']=={'13':[12,13]}
    assert m['gfsPhaseSupport']['schema']==2 and m['gfsPhaseSupport']['product']=='gfs-phase-support-v2' and m['gfsPhaseSupport']['instantPtypeField']=='gfsInstantPtype' and m['gfsPhaseSupport']['legacyPhaseField']=='ptype'
    for k,value in wire.items():
        packet=json.load(gzip.open(Path(d)/f'13-{k}.json.gz'));assert packet['values']==value
print('PASS: 10 additional original NOAA GRIB records; exact phase support, invalid fraction missing, generation-bound maps and points')

p = argparse.ArgumentParser()
p.add_argument('--snapshot-git')
p.add_argument('--revision', default='FETCH_HEAD')
p.add_argument('--output')
args = p.parse_args()
if not args.snapshot_git:
    print('PASS: independent 3-hour product; fail-closed horizon and nested size accounting')
    raise SystemExit(0)

assert args.output
base = ['git','-C',args.snapshot_git]
revision = subprocess.check_output(base+['rev-parse',args.revision],text=True).strip()
data = json.loads(subprocess.check_output(base+['show',revision+':index.json']))
assert data['model']=='GFS' and set(step_hours)<=set(data['hours'])
grid = data['grid']
root = Path(args.output)
m = Maps(root, 'GFS', data['run'], data['hours'], points=False, extended_points=True)
t = m.extended_points
# Match the published map cycle and snapshot production timestamp in the replay.
t.meta['generated'] = data['generated']
probes = {'Freilingen':(7.84,50.56),'Berlin':(13.405,52.52),'Flensburg':(9.43,54.79),
          'Oberstdorf':(10.28,47.41),'Dresden':(13.74,51.05)}
expected={}
def pixel(o, x, y, nx):
    return struct.unpack_from('<h',base64.b64decode(o),2*(y*nx+x))[0]
with subprocess.Popen(base+['cat-file','--batch'],stdin=subprocess.PIPE,stdout=subprocess.PIPE) as cat:
    for h in step_hours:
        packed={}
        for f in sorted(native['GFS_DE_EXTENDED_FIELDS'] & set(data['frames'][str(h)])):
            cat.stdin.write(f'{revision}:{h}-{f}.json.gz\n'.encode());cat.stdin.flush()
            _,typ,n=cat.stdout.readline().split(); assert typ==b'blob'
            packet=json.loads(gzip.decompress(cat.stdout.read(int(n)))); assert cat.stdout.read(1)==b'\n'
            assert (packet['run'],packet['generated'],packet['hour'],packet['field'])==(data['run'],data['generated'],h,f)
            assert len(base64.b64decode(packet['values'],validate=True))==grid['nx']*grid['ny']*2
            packed[f]=packet['values']
        assert required <= packed.keys()
        m.add_extended_points(grid,h,packed,data['scales'])
        if h in (0, 120, 381, 384):
            for name,(lon,lat) in probes.items():
                x=round((lon-grid['west'])/grid['step']);y=round((lat-grid['south'])/grid['step'])
                expected[name,h]=(x,y,{f:pixel(packed[f],x,y,grid['nx']) for f in packed})
    cat.stdin.close()
t.finish()
manifest=json.loads((root/'extended/point-index.json').read_text())
assert manifest['hours']==list(step_hours) and len(manifest['hours'])==129
size=t.meta['tileSize']; totals=[]
for (name,h),(x,y,fields) in expected.items():
    tx,ty=x//size,y//size
    tile=root/'extended'/f'point-{tx}-{ty}.json.gz'
    obj=json.loads(gzip.decompress(tile.read_bytes()))
    assert obj['run']==data['run'] and obj['generated']==data['generated']
    assert [int(k) for k in obj['frames']]==list(step_hours)
    nx=min(size,grid['nx']-tx*size)
    got={f:pixel(obj['frames'][str(h)][f],x%size,y%size,nx) for f in fields}
    assert got==fields and all(got[f]!=grid['missing'] for f in required)
    if h==384: print(f"{name}: +384 {got['temp2']*manifest['scales']['temp2']:.1f} C, all core cells match real map")
    totals.append(tile.stat().st_size)
print(f"PASS: {revision} {data['run']}, all 129 real fields preserved; largest tested single location download {max(totals):,} bytes")
check_size(root)
