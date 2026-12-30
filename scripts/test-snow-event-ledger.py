"""Local CI regression for dedicated point evidence and fail-open native publication."""
import tempfile,runpy,json,pathlib,base64,gzip,numpy as np
here=pathlib.Path(__file__).parent
new=runpy.run_path(str(here/'ingest-native-maps.py'));Maps=new['Maps'];check=runpy.run_path(str(here/'check-native-snapshot-size.py'));w=here.parent/'.github/workflows/native-maps.yml'
if not w.exists():w=here/'native-maps.yml'
text=w.read_text();assert text.count('if ! python scripts/check-native-snapshot-size.py "$dir" --drop-optional-snow-event; then')==2
assert text.count('if [ -f "$dir/snow-event/point-index.json" ]; then git -C "$dir" add -- snow-event; fi')==2
assert text.count('python scripts/test-snow-event-ledger.py')==1
fields=new['CORE']|new['IFS_SNOW_EVENT_FIELDS'];hours=[0,3,6,9];g=dict(west=7.,south=50.,step=.1,nx=26,ny=25,scale=.1,missing=-32768);a=np.arange(26*25,dtype='<i2').reshape((25,26));
def create(root,with_ledger=False,missing=False):
 m=Maps(root,'IFS','2026-12-30T00:00:00+00:00',hours,points=True);m.meta['generated']=m.points.meta['generated']='2026-12-30T10:06:40+00:00'
 if with_ledger:m.enable_ifs_snow_event_points('ifs-de',.1,hours)
 for h in hours:
  packet={k:base64.b64encode((a+h).tobytes()).decode() for k in fields}
  if missing and h==3:packet.pop('snowWaterTotal')
  m.add(g,h,packet,{k:.1 for k in packet})
 m.finish();return m
with tempfile.TemporaryDirectory() as d:
 root=pathlib.Path(d);a1=create(root/'old');a2=create(root/'new',True)
 p=json.loads((a1.root/'index.json').read_text());q=json.loads((a2.root/'index.json').read_text());l=q.pop('snowEventLedger');assert p==q and l['hours']==hours
 for f in a1.root.glob('*.json.gz'):assert gzip.decompress(f.read_bytes())==gzip.decompress((a2.root/f.name).read_bytes())
 assert (a1.root/'point-index.json').read_bytes()==(a2.root/'point-index.json').read_bytes()
 m=json.loads((a2.root/'snow-event/point-index.json').read_text());assert m['hours']==hours and m['sourceMapGenerated']==p['generated'];assert all(set(m['frames'][str(h)])==new['IFS_SNOW_EVENT_FIELDS'] for h in hours)
 for f in (a2.root/'snow-event').glob('point-*.json.gz'):
  t=json.loads(gzip.decompress(f.read_bytes()));x,y=map(int,t['key'].split('-'))
  for h,ff in t['frames'].items():
   for k,v in ff.items():assert base64.b64decode(v)==(a+int(h))[y*24:(y+1)*24,x*24:(x+1)*24].tobytes()
 # Simulate the real size guard with original warning-bundle evidence. Limit
 # is midway between actual optional and legacy sizes; optional must vanish
 # before the workflow reaches the legacy warning-bundle removal step.
 wb=a2.root/'warning-bundle';wb.mkdir();(wb/'index.json').write_text('{}');(wb/'000.zip').write_bytes(b'old-warning-bundle');size=check['check_size'](a2.root);cap=size-l['compressedBytes']//2
 assert check['check_size_with_optional_snow_event'](a2.root,cap)<cap;assert (wb/'000.zip').read_bytes()==b'old-warning-bundle';assert not (a2.root/'snow-event').exists() and 'snowEventLedger' not in json.loads((a2.root/'index.json').read_text());assert json.loads((a2.root/'index.json').read_text())==p
 # Existing legacy cap behavior if no optional data was generated.
 try:check['check_size_with_optional_snow_event'](a2.root,1);raise AssertionError('oversize legacy accepted')
 except ValueError:pass
 bad=create(root/'missing',True,True);assert (bad.root/'index.json').exists() and not (bad.root/'snow-event').exists() and 'snowEventLedger' not in json.loads((bad.root/'index.json').read_text())
print('PASS optional regional snow evidence is lossless, existing native and full point packets unchanged, optional ledger dropped before warning bundle, missing data fail open, both native/fallback staging guards asserted.')
