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

# Original D2 Germany 06Z snapshot 27116b10607e86b858a8032f425f3ef0b1b3dac3,
# source cell x202/y213 (7.84/50.56), published 08:38:51Z before user screenshot.
# Exact original packed .1 mm / .1 C values; WW is integer.
ledger=runpy.run_path(str(here/'native-d2-snow-ledger.py'));exact=ledger['exact_hour'];missing=ledger['MISSING'];
actual={'21': {'rainTotal': 42, 'snowGspTotal': 0, 'snowConTotal': 13, 'ww': 85, 'temp2': 17}, '22': {'rainTotal': 43, 'snowGspTotal': 0, 'snowConTotal': 13, 'ww': 3, 'temp2': 16}, '35': {'rainTotal': 184, 'snowGspTotal': 115, 'snowConTotal': 15, 'ww': 73, 'temp2': 4}, '36': {'rainTotal': 190, 'snowGspTotal': 119, 'snowConTotal': 15, 'ww': 71, 'temp2': 7}, '37': {'rainTotal': 199, 'snowGspTotal': 119, 'snowConTotal': 16, 'ww': 61, 'temp2': 12}, '38': {'rainTotal': 214, 'snowGspTotal': 119, 'snowConTotal': 17, 'ww': 61, 'temp2': 26}, '39': {'rainTotal': 220, 'snowGspTotal': 119, 'snowConTotal': 20, 'ww': 71, 'temp2': 25}, '40': {'rainTotal': 230, 'snowGspTotal': 119, 'snowConTotal': 21, 'ww': 61, 'temp2': 21}, '41': {'rainTotal': 238, 'snowGspTotal': 119, 'snowConTotal': 21, 'ww': 61, 'temp2': 10}}
def packed_at(h):return {k:np.array([v],np.int32) for k,v in actual[str(h)].items()}
assert int(exact(packed_at(21),packed_at(22))[0])==0 # resolved solid water zero despite WW3 trace precipitation
values=[int(exact(packed_at(h-1),packed_at(h))[0]) for h in range(36,42)]
assert values==[616,139,100,300,112,0] and abs(sum(values)*ledger['SCALE']-.5068)<1e-10
# Unknown phase and missing components remain missing, never inferred dry.
a=packed_at(21); b=packed_at(22); b['snowConTotal'][0]=-32768
assert int(exact(a,b)[0])==missing
b['ww'][0]=71;assert int(exact(a,b)[0])==127 # 0.1mm solid fallback with actual snow WW
b['ww'][0]=3; b['rainTotal'][0]=a['rainTotal'][0];assert int(exact(a,b)[0])==0
# Source reset/temperature missing do not yield a fake amount.
a=packed_at(35); b=packed_at(36); b['temp2'][0]=-32768;assert int(exact(a,b)[0])==missing
# Actual tiny-grid full-horizon source writes every original map field
# and must drop optional evidence, not core data, without the 600k reserve.
def d2_create(root,enabled):
 g=dict(west=7.8,south=50.5,step=.02,nx=2,ny=2,scale=.1,missing=-32768)
 m=Maps(root,'ICON-D2','2026-12-31T06:00:00+00:00',list(range(49)),points=False);m.meta['generated']='2026-12-31T08:03:27+00:00';m.meta['sourceGrid']={'type':'unstructured_grid','mapping':'nearest-cell-center','uuid':'a'*32}
 if enabled:m.enable_d2_snow_ledger()
 proof=m.d2_snow_ledger if enabled else None
 for h in range(49):
  vals={k:(h if k in ('rainTotal','snowGspTotal','snowConTotal') else 71 if k=='ww' else 0) for k in new['CORE']|ledger['FIELDS']|{'tground'}}
  if h==0:vals.pop('ww',None)
  frame={k:base64.b64encode(np.full(4,v,dtype='<i2').tobytes()).decode() for k,v in vals.items()}
  m.add(g,h,frame,{k:1 if k=='ww' else .1 for k in frame})
 if proof is not None:
  assert all(f'{h}-tground.json.gz' in {row[0] for row in proof.comp} for h in range(49))
  for row in proof.comp:
   if row[0].endswith('-tground.json.gz'):
    assert row[2]<=row[1]
 m.finish();return m
with tempfile.TemporaryDirectory() as d:
 root=pathlib.Path(d);a=d2_create(root/'old',False);b=d2_create(root/'new',True)
 assert not (b.root/'snow-event').exists() and 'snowEventLedger' not in b.meta
 for f in a.root.glob('*.json.gz'):assert gzip.decompress(f.read_bytes())==gzip.decompress((b.root/f.name).read_bytes())
 assert a.meta==b.meta and check['check_size_with_optional_snow_event'](b.root)>0
print('PASS actual D2 06Z Freilingen hourly snow evidence; zero/missing distinction; insufficient measured storage reserve preserves original native bytes')
