"""Offline verifier for WetterNah's small archived station forecast extracts.

Read only pinned forecast and independent DWD SYNOP observation packets.
No model download, publication, tuning, or extrapolation occurs here.
"""
import argparse
from collections import defaultdict
from datetime import datetime, timezone
import gzip
import hashlib
from io import BytesIO
import json
import math
from pathlib import Path
import re
import statistics

SCHEMA = 'wetternah-qa-station-forecasts-v1'
MINUTE = 60
HOUR = 3600
MAX_INPUT = 32 * 1024 * 1024
MARGIN_KM = .15
FIELDS = ('temp2', 'visibility', 'snowdepth')

def ts(s):
    v = datetime.fromisoformat(s)
    if v.utcoffset() != timezone.utc.utcoffset(None):
        raise ValueError(f'Expected an explicit UTC timestamp, got {s!r}')
    return v.timestamp()

def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)

def disk_packet(path):
    with Path(path).open('rb') as f:
        raw = f.read(MAX_INPUT + 1)
    if len(raw) > MAX_INPUT:
        raise ValueError(f'Input too large: {path}')
    if raw[:2] == b'\x1f\x8b':
        with gzip.GzipFile(fileobj=BytesIO(raw), mode='rb') as f:
            data = f.read(MAX_INPUT + 1)
    else:
        data = raw
    if len(data) > MAX_INPUT:
        raise ValueError(f'Decoded input too large: {path}')
    return json.loads(data), hashlib.sha256(raw).hexdigest()

def observation_index(packets, as_of):
    index = {}
    for packet in sorted(packets, key=lambda p:p['generated']):
        gen = packet['generated']
        if (packet.get('schema') != 1 or packet.get('product') != 'DWD-SYNOP-observations'
                or not number(gen) or gen > as_of or not isinstance(packet.get('rows'), list)):
            raise ValueError('Expected validated DWD SYNOP input, not a model or future packet')
        for r in packet['rows']:
            ident,t,x,y,z=(r.get(k) for k in ('id','time','lon','lat','height'))
            v=r.get('values')
            if (not isinstance(ident,str) or not all(map(number,(t,x,y,z))) or t>gen
                    or not 4<=x<=17 or not 46<=y<=56 or not -100<=z<=3200 or not isinstance(v,dict)):
                continue
            key=(ident,t)
            # Later official packets may correct same-time readings. Keep the
            # whole latest row; never combine fields from distant times.
            old=index.get(key)
            if old and old[0]==gen and old[1]!=r:
                raise ValueError(f'Ambiguous same-generation observations for {key}')
            index[key]=(gen,r)
    return {k:x[1] for k,x in index.items()}

def band(lead, boundaries):
    for a,b in boundaries:
        if a<=lead<=b:
            return f'{a}–{b} h'
    return 'other'

def altitude(h):
    if h<300:return '<300 m'
    if h<800:return '300–799 m'
    return '≥800 m'

def region(lat):
    # Explicit latitude bands, not administrative state boundaries.
    return 'north-53+' if lat >= 53 else 'mid-50-to-53' if lat >= 50 else 'south-below-50'

def matched_rows(archive, observations, as_of, verified_2m=False):
    if (archive.get('format') != SCHEMA or archive.get('model') not in ('ICON-D2','ICON-EU')
            or not isinstance(archive.get('stations'), dict) or not isinstance(archive.get('snapshots'),list)):
        raise ValueError('Expected the audited ICON station archive v1')
    expected={'temp2':'°C','visibility':'km','snowdepth':'cm'}
    if any(archive.get('fields',{}).get(k)!=v for k,v in expected.items()):
        raise ValueError('Unexpected archive field units')
    selected={}
    seen=set()
    blocked=defaultdict(int)
    for snap in archive['snapshots']:
        run,generated,capture=(ts(snap[key]) for key in ('run','generated','capturedAt'))
        digest=snap.get('pointIndexSHA256')
        if not (run<=generated<=capture<=as_of and isinstance(digest,str) and re.fullmatch(r'[0-9a-f]{64}',digest)):
            raise ValueError('Archive provenance is incomplete or in the future')
        leads=snap['leads']
        if not isinstance(leads,list) or not leads or leads!=list(range(1,1+len(leads))) or len(leads)>48:
            raise ValueError('Unexpected archive lead hours')
        if (run,generated,capture) in seen:
            raise ValueError('Duplicate forecast archive snapshot')
        seen.add((run,generated,capture))
        for ident,station in snap['sites'].items():
            if ident not in archive['stations']:
                raise ValueError('Unknown station in archive')
            name,x,y=archive['stations'][ident]
            if not (isinstance(name,str) and number(x) and number(y)):
                raise ValueError('Malformed archived station')
            values=station['values']
            if any(not isinstance(values.get(f),list) or len(values[f])!=len(leads) for f in FIELDS):
                raise ValueError('Malformed archive value series')
            for i,lead in enumerate(leads):
                valid=run+lead*HOUR
                if valid<=capture:
                    blocked['notArchivedBeforeValid']+=1
                    continue
                if valid>as_of:
                    blocked['notYetValid']+=1
                    continue
                o=observations.get((ident,valid))
                if not o:
                    blocked['noTimeAndStationMatch']+=1
                    continue
                d=111.195*math.hypot((o['lon']-x)*math.cos(math.radians(y)),o['lat']-y)
                if d>MARGIN_KM:
                    blocked['stationDistanceExceeded']+=1
                    continue
                vals=o['values']; pairs={}
                for modelkey,obskey,scale,low,high in (
                    ('temp2','temp2',1,-65,55),
                    ('visibility','visibility',1000,0,150000),
                    ('snowdepth','snowDepth',1,0,1500),
                ):
                    if modelkey=='temp2' and not verified_2m:continue
                    p,obs=values[modelkey][i],vals.get(obskey)
                    if number(p) and number(obs) and low<=p*scale<=high and low<=obs<=high:
                        pairs[modelkey]=(p*scale,obs)
                # One target per model/time/site. Newest independently
                # archived candidate wins; do not shop across values.
                key=(ident,valid)
                old=selected.get(key)
                if not old or (run,generated,-capture)>old[0]:
                    selected[key]=((run,generated,-capture),{
                        'station':ident,'valid':valid,'run':snap['run'],'lead':lead,'height':o['height'],
                        'region':region(o['lat']),
                        'frostObserved':vals['temp2']<0 if verified_2m and number(vals.get('temp2')) else None,
                        'lowVisibilityObserved':vals['visibility']<1000 if number(vals.get('visibility')) else None,
                        'lightWindObserved':vals['wind']<10 if number(vals.get('wind')) else None,
                        'pairs':pairs})
    rows=[selected[k][1] for k in sorted(selected)]
    blocked['noComparableFields']=sum(not row['pairs'] for row in rows)
    return rows,dict(blocked)

def field_score(field, pairs):
    if not pairs:return {'n':0}
    err=[p-o for p,o in pairs]
    out={'n':len(err),'mae':round(statistics.mean(map(abs,err)),3),'bias':round(statistics.mean(err),3),'maxAbs':round(max(map(abs,err)),3)}
    if field in ('temp2','visibility'):
        threshold=0 if field=='temp2' else 1000
        out['misses']=sum(o<threshold<=p for p,o in pairs)
        out['falseAlarms']=sum(p<threshold<=o for p,o in pairs)
        out['observedEvents']=sum(o<threshold for _,o in pairs)
        out['hits']=out['observedEvents']-out['misses']
    return out

def summarize(rows):
    grouped=defaultdict(list)
    grouped['all']=[]
    for r in rows:
        keys=['all','height/'+altitude(r['height']),
              'lead/'+band(r['lead'],[(1,3),(4,6),(7,12),(13,24),(25,48)]),
              'run/'+r['run'], 'region/'+r['region'],
              'valid-day/'+datetime.fromtimestamp(r['valid'],timezone.utc).strftime('%Y-%m-%d')]
        if r['frostObserved'] is not None:
            keys.append('regime/frost' if r['frostObserved'] else 'regime/no-frost')
        if r['lowVisibilityObserved'] is not None:
            keys.append('regime/low-vis' if r['lowVisibilityObserved'] else 'regime/no-low-vis')
        if r['lightWindObserved'] is not None:
            keys.append('regime/light-wind' if r['lightWindObserved'] else 'regime/not-light-wind')
        for k in keys:grouped[k].append(r)
    return {k:{'sites':len({r['station'] for r in rs}),'siteTimes':len(rs),
            'fieldSites':{f:len({r['station'] for r in rs if f in r['pairs']}) for f in FIELDS},
            **{f:field_score(f,[r['pairs'][f] for r in rs if f in r['pairs']]) for f in FIELDS}}
            for k,rs in sorted(grouped.items())}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive',action='append',required=True)
    parser.add_argument('--observations',action='append',required=True)
    parser.add_argument('--as-of',required=True,help='Explicit UTC cutoff to reproduce results')
    parser.add_argument('--verified-2m-input',action='store_true',
                        help='Score temperature only after all observation packets are verified to use exclusively 2 m descriptors')
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args()
    as_of=ts(args.as_of)
    obs=[disk_packet(p) for p in args.observations]
    index=observation_index([p for p,_ in obs],as_of)
    scores={}
    for path in args.archive:
        a,sha=disk_packet(path)
        if a.get('model') in scores:raise ValueError('One archive per model; combine archive snapshots before scoring')
        rows,exclusions=matched_rows(a,index,as_of,args.verified_2m_input)
        scores[a['model']]={'archiveSHA256':sha,'eligibleSiteTimes':len(rows),'excludedSiteTimes':exclusions,
                            'archiveSites':len(a['stations']),
                            'latestCapture':max((s['capturedAt'] for s in a['snapshots']),default=None),'scores':summarize(rows)}
    result={'format':'wetternah-station-forecast-verification-v1','asOf':args.as_of,
            'observationsSHA256':[sha for _,sha in obs],
            'temperatureInputExplicitlyVerified2m': args.verified_2m_input,
            'cautions':['One latest prospectively captured run per model/target',
                        'Station/valid-time matches only; ≤150 m coordinate tolerance',
                        'Temperature requires a height-qualified official SYNOP input',
                        'Repeated hours at one station are not independent',
                        'No snow-cover-to-new-snow substitution; no national acceptance or calibration'],
            'models':scores}
    args.out.parent.mkdir(parents=True,exist_ok=True)
    args.out.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+'\n')

if __name__=='__main__':main()
