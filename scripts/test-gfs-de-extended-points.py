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
