"""Small regression with archived ICON and independent real SYNOP station rows."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import runpy

here=Path(__file__).parent
api=runpy.run_path(str(here/'score-qa-station-forecasts.py'))
fixture=json.loads((here/'fixtures'/'score-station-forecasts-real-20261203.json').read_text())
as_of=api['ts']('2026-12-03T10:22:00Z')
data=fixture['archive']
observation=fixture['observations']
index=api['observation_index']([observation],as_of)

# No temperature statistics by default: old SYNOP snapshots can contain
# 5 cm data incorrectly labeled temp2. Explicitly verified inputs opt in.
rows,exclusions=api['matched_rows'](data,index,as_of)
s=api['summarize'](rows)
assert len(rows)==6 and s['all']['temp2']=={'n':0},s
assert s['all']['visibility']['observedEvents']==3 and s['all']['visibility']['misses']==3,s
assert s['all']['snowdepth']['n']==6,s

rows,exclusions=api['matched_rows'](data,index,as_of,verified_2m=True)
s=api['summarize'](rows)
assert s['all']['sites']==2 and s['all']['siteTimes']==6
assert s['all']['temp2']['mae']==3.0,s['all']['temp2']
assert s['all']['temp2']['misses']==3 and s['all']['temp2']['falseAlarms']==0,s
assert s['lead/4–6 h']['siteTimes']==4 and s['lead/7–12 h']['siteTimes']==2

assert s['all']['temp2']['hits']==0 and s['all']['fieldSites']['temp2']==2
assert s['region/mid-50-to-53']['siteTimes']==3 and s['region/south-below-50']['siteTimes']==3

# Missing values remain missing in the selected run. Do not select from an
# older run just because the selected forecast lacks a comparable field.
newer=deepcopy(data)
next_snap=deepcopy(data['snapshots'][0])
next_snap['run']='2026-12-03T04:00:00Z'
for record in next_snap['sites'].values():
    for field in ('temp2','visibility','snowdepth'):
        record['values'][field]=[None]*len(next_snap['leads'])
newer['snapshots'].append(next_snap)
rows,why=api['matched_rows'](newer,index,as_of,verified_2m=True)
assert len(rows)==6 and all(not row['pairs'] for row in rows),rows
assert why['noComparableFields']==6
assert api['summarize'](rows)['all']['temp2']=={'n':0}

# A run that was captured after its target must not enter QA retrospectively.
late=deepcopy(data)
late['snapshots'][0]['capturedAt']='2026-12-03T09:00:00Z'
rows,why=api['matched_rows'](late,index,as_of,verified_2m=True)
assert len(rows)==2 and all(r['valid']>api['ts']('2026-12-03T09:00:00Z') for r in rows),rows
assert why['notArchivedBeforeValid']>exclusions['notArchivedBeforeValid']

# No acceptance of duplicate snapshots, wrong units, future observations
# or moved stations. These alter metadata only, not weather measurements.
for attr,value in [('fields',{'temp2':'K'}),('snapshots',data['snapshots']*2)]:
 bad={**data,attr:value}
 try:api['matched_rows'](bad,index,as_of)
 except ValueError:pass
 else:raise AssertionError(attr)
try:api['observation_index']([{**observation,'generated':as_of+1}],as_of)
except ValueError:pass
else:raise AssertionError('Future packet must be rejected')
move=deepcopy(data);move['stations']['10963'][1]+=.15
rows,why=api['matched_rows'](move,index,as_of)
assert len(rows)==3 and why['stationDistanceExceeded']==3,why
empty=deepcopy(data);empty['snapshots']=[]
rows,_=api['matched_rows'](empty,index,as_of)
assert api['summarize'](rows)['all']['siteTimes']==0
with tempfile.TemporaryDirectory() as dest:
 p=Path(dest)/'record.json'
 p.write_text(json.dumps(observation))
 parsed,digest=api['disk_packet'](p)
 assert parsed==observation and len(digest)==64

# Readiness is distinct from skill, uses the initialization timestamp rather
# than the GitHub commit time, and does not infer a third automatic cycle.
runner=runpy.run_path(str(here/'run-station-forecast-qa.py'))
snap=data['snapshots'][0]
info={'latestRun':snap['run'],'latestCapture':snap['capturedAt']}
probe=runner['archive_readiness']
assert probe('d2',data,info,api,api['ts'](snap['run'])+9*3600)['freshness']=='stale'
assert probe('eu',data,info,api,api['ts'](snap['run'])+9*3600)['freshness']=='within-limit'
assert not probe('d2',data,info,api,as_of)['multipleCapturedRuns']
assert probe('d2',data,info,api,api['ts'](snap['run'])+6*3600)['freshness']=='within-limit'
assert probe('d2',data,info,api,api['ts'](snap['run'])+6*3600+1)['freshness']=='stale'
assert probe('d2',newer,info,api,as_of)['multipleCapturedRuns']
future_info={**info,'latestCapture':'2026-12-04T10:00:00Z'}
assert probe('d2',data,future_info,api,as_of)['freshness']=='invalid-clock'
assert not probe('d2',empty,info,api,as_of)['multipleCapturedRuns']
print('PASS: real archive and observation alignment, frost/visibility/snow, 2 m opt-in, no hindsight, strict units and coordinates')

# Bounded transport uses producer archive contract, not previous 512 KiB cap.
# Payload is synthetic transport data, not a meteorological sample.
import gzip
from io import BytesIO
from unittest.mock import patch
contract=runner['archive_contract']
assert runner['compressed_limits']['d2']==runner['compressed_limits']['eu']==contract['MAX_BYTES']==2*1024*1024
assert api['MAX_INPUT']==contract['MAX_RAW_BYTES']==32*1024*1024
class DummyOpener:
    def __init__(self, value): self.value=value
    def open(self, request, timeout): return BytesIO(self.value)
read=runner['read']
for size in (549550, contract['MAX_BYTES']):
    payload=b'x'*size
    with patch.dict(read.__globals__, {'build_opener': lambda _:DummyOpener(payload)}):
        assert len(read('https://example.invalid/archive.gz',runner['compressed_limits']['d2']))==size
with patch.dict(read.__globals__, {'build_opener': lambda _:DummyOpener(b'x'*(contract['MAX_BYTES']+1))}):
    try: read('https://example.invalid/archive.gz',runner['compressed_limits']['d2'])
    except ValueError: pass
    else: raise AssertionError('Oversize body accepted')
with tempfile.TemporaryDirectory() as dest:
    p=Path(dest)/'record.json.gz'
    p.write_bytes(gzip.compress(b' '* (contract['MAX_RAW_BYTES']+1)))
    try: api['disk_packet'](p)
    except ValueError: pass
    else: raise AssertionError('Oversized decoded body accepted')
    p.write_bytes(gzip.compress(b'{}')[:-3])
    try: api['disk_packet'](p)
    except EOFError: pass
    else: raise AssertionError('Truncated gzip accepted')
# Strict contract identity / retention / duplicate protection without altering
# source values, compared with full matching controls above.
archive={**data,'fields':contract['FIELDS'],'stations':contract['STATIONS']}
runner['validate_archive_contract'](archive)
for bad in ({**archive,'snapshots':[]}, {**archive,'snapshots':archive['snapshots']*2},
            {**archive,'fields':{'temp2':'K'}}, {**archive,'snapshots':archive['snapshots']*113}):
    try: runner['validate_archive_contract'](bad)
    except ValueError: pass
    else: raise AssertionError('Malformed archive accepted')
status=runner['qa_status']
ready={'verified2m':True,'observationPacketAgeSeconds':60,'models':{'D2':{'pairedSiteTimes':1,'fieldEvidence':{'temp2':'measured','visibility':'measured','snowdepth':'measured'},'inputReadiness':{'freshness':'within-limit','multipleCapturedRuns':True}}}}
assert status(ready,False)=='scored'
assert status({**ready,'models':{'D2':{**ready['models']['D2'],'fieldEvidence':{'temp2':'measured','visibility':'unscored-no-pairs','snowdepth':'measured'}}}},False)=='scored-partial-fields'
assert status({**ready,'verified2m':False},False)=='historical-scores-live-evidence-incomplete'
assert status({**ready,'observationPacketAgeSeconds':10801},False)=='historical-scores-live-evidence-incomplete'
assert status({**ready,'models':{'D2':{'pairedSiteTimes':0}}},False)=='insufficient-comparable-pairs'
print('PASS: producer-bound reader, gzip limits/truncation, archive retention/duplicates and explicit missing-evidence state')
