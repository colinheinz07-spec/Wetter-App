"""Small rolling QA extract from same-run native point tiles; no new model fetch."""
import argparse
import base64
import datetime as dt
import gzip
import hashlib
import json
import math
from pathlib import Path
import struct

UTC=dt.timezone.utc
MAX_AGE=dt.timedelta(days=14)
MAX_RUNS=112
MAX_BYTES=2*1024*1024
MAX_RAW_BYTES=32*1024*1024
SCHEMA='wetternah-qa-station-forecasts-v1'
FILENAME='qa-station-forecasts.json.gz'
FIELDS={'temp2':'°C','tground':'°C','wind':'km/h','gust':'km/h',
        'visibility':'km','ww':'source code','rainTotal':'mm',
        'snowdepth':'cm','snowGspTotal':'mm water equivalent','snowConTotal':'mm water equivalent'}
# IDs are SYNOP WIGOS local identifiers (not all equal to CDC station IDs).
# Station coordinates are fixed QA targets, not a meteorological interpolation.
STATIONS={
 '10113':['Norderney',7.15192,53.71230],
 '10147':['Hamburg-Fuhlsbuettel',9.98810,53.63317],
 '10384':['Berlin-Tempelhof',13.40198,52.46755],
 '10453':['Brocken',10.61828,51.79861],
 '10469':['Leipzig/Halle',12.23958,51.43471],
 '10488':['Dresden-Klotzsche',13.75425,51.12780],
 '10526':['Marienberg, Bad',7.96026,50.66206],
 '10548':['Meiningen',10.37714,50.56113],
 '10582':['Zinnwald-Georgenfeld',13.75161,50.73135],
 '10609':['Trier-Petrisberg',6.65831,49.74789],
 '10908':['Feldberg/Schwarzwald',8.00379,47.87484],
 '10948':['Oberstdorf',10.27588,47.39843],
 '10961':['Zugspitze',10.98476,47.42104],
 '10963':['Garmisch-Partenkirchen',11.06213,47.48299],
 '2708':['Bad Kohlgrub-Rosshof',11.08050,47.66520],
 '3307':['Mittenwald-Buckelwiesen',11.26490,47.48140],
 '3340':['Montabaur',7.80612,50.43826],
}

def when(value):
    t=dt.datetime.fromisoformat(value)
    if t.utcoffset()!=dt.timedelta(0):raise ValueError('Expected UTC timestamp')
    return t

def gzip_json(path,compressed_cap=MAX_BYTES):
    if path.stat().st_size>compressed_cap:raise ValueError('QA input exceeds size cap')
    with gzip.open(path,'rb') as stream: raw=stream.read(MAX_RAW_BYTES+1)
    if len(raw)>MAX_RAW_BYTES:raise ValueError('QA input exceeds decoded size cap')
    return json.loads(raw)

def sample(directory,captured):
    manifest_path=directory/'point-index.json'
    if manifest_path.stat().st_size>1024*1024:raise ValueError('Point index too large')
    manifest_raw=manifest_path.read_bytes()
    m=json.loads(manifest_raw)
    run,generated=when(m['run']),when(m['generated'])
    grid=m['grid'];size=m['tileSize'];hours=m['hours']
    if (m['schema']!=3 or m['model'] not in ('ICON-D2','ICON-EU')
        or not run<=generated<=captured or len(hours)<2 or hours!=list(range(len(hours)))
        or len(hours)>49 or type(size) is not int or not 1<=size<=100
        or not all(math.isfinite(grid[key]) for key in ('west','south','step'))
        or not 0<grid['step']<=.25 or grid['missing']!=-32768):
        raise ValueError('Unexpected point forecast metadata')
    leads=hours[1:]  # +0 is an initial state, not a forecast verification lead.
    tiles={};rows={}
    for sid,(_,lon,lat) in STATIONS.items():
        x=math.floor((lon-grid['west'])/grid['step']+.5)
        y=math.floor((lat-grid['south'])/grid['step']+.5)
        if not (0<=x<grid['nx'] and 0<=y<grid['ny']):continue
        tile_x,tile_y=x//size,y//size;key=f'{tile_x}-{tile_y}'
        nx,ny=min(size,grid['nx']-tile_x*size),min(size,grid['ny']-tile_y*size)
        if key not in tiles:
            p=gzip_json(directory/f'point-{key}.json.gz')
            if p['schema']!=3 or p['key']!=key or p['run']!=m['run'] or p['generated']!=m['generated']:
                raise ValueError(f'Tile {key} belongs to another snapshot')
            arrays={}
            for h in leads:
                declared=m['frames'][str(h)]
                f=p['frames'][str(h)]
                for field in FIELDS.keys() & set(declared):
                    packed=base64.b64decode(f[field],validate=True)
                    if len(packed)!=2*nx*ny:raise ValueError(f'Wrong tile shape: {key}/{h}/{field}')
                    scale=m['scales'][field]
                    if not math.isfinite(scale) or scale<=0:raise ValueError(f'Bad scale for {field}')
                    arrays[h,field]=(packed,scale)
            tiles[key]=arrays
        index=2*((y%size)*nx+x%size)
        values={}
        for field in FIELDS:
            series=[]
            for h in leads:
                a=tiles[key].get((h,field))
                raw=struct.unpack_from('<h',a[0],index)[0] if a else grid['missing']
                series.append(None if raw==grid['missing'] else round(raw*a[1],4))
            values[field]=series
        rows[sid]={'grid':(round(grid['west']+x*grid['step'],6),round(grid['south']+y*grid['step'],6)),
                   'values':values}
    if not rows or not any(any(v is not None for v in x['values']['temp2']) for x in rows.values()):
        raise ValueError('No verified temperature data from station points')
    return m['model'],{'run':m['run'],'generated':m['generated'],'capturedAt':captured.isoformat(),
                       'pointIndexSHA256':hashlib.sha256(manifest_raw).hexdigest(),
                       'leads':leads,'sites':rows}

def archive_packet(model,current,previous,captured):
    header={'format':SCHEMA,'model':model,'fields':FIELDS,'stations':STATIONS}
    if previous is not None and any(previous.get(k)!=v for k,v in header.items()):
        raise ValueError('Incompatible prior QA archive')
    snapshots={}
    for r in [current,*(previous or {}).get('snapshots',[])]:
        issue,generated,seen=when(r['run']),when(r['generated']),when(r['capturedAt'])
        if not issue<=generated<=seen<=captured:raise ValueError('Invalid snapshot timestamps')
        if captured-MAX_AGE<=issue:
            k=(issue,generated)
            if k not in snapshots or seen<when(snapshots[k]['capturedAt']):snapshots[k]=r
    ordered=[snapshots[k] for k in sorted(snapshots,reverse=True)[:MAX_RUNS]]
    if not ordered:raise ValueError('No results inside archive retention window')
    while ordered:
        raw=json.dumps({**header,'snapshots':ordered},separators=(',',':'),allow_nan=False).encode()
        z=gzip.compress(raw,compresslevel=6,mtime=0)
        if len(z)<=MAX_BYTES and len(raw)<=MAX_RAW_BYTES:return z
        ordered.pop()
    raise ValueError('Even one snapshot exceeds archive size cap')

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tiles',type=Path)
    parser.add_argument('--previous',type=Path)
    args=parser.parse_args()
    captured=dt.datetime.now(UTC)
    model,current=sample(args.tiles,captured)
    previous=gzip_json(args.previous) if args.previous else None
    data=archive_packet(model,current,previous,captured)
    out=args.tiles/FILENAME;temporary=out.with_suffix('.tmp')
    temporary.write_bytes(data);temporary.replace(out)
    print(f'{model} {current["run"]}: {len(current["sites"])} sites, {len(current["leads"])} leads, {len(data)} bytes archive')
if __name__=='__main__':main()
