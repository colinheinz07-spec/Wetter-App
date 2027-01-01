"""Small native-grid forecast tiles for location requests, not map rendering.

Each tile contains every forecast step on exactly the published grid. Temporary
per-tile streams bound memory; no national forecast raster is sent to a phone.
"""
import base64
import gzip
import json
import re
from pathlib import Path
import tempfile
import numpy as np

CORE = {'temp2', 'dew', 'wind', 'slp', 'cloud', 'rainTotal'}
QUICK = CORE | {'ww','ptype','rh2','gust','winddir','visibility','lowcloud','snowdepth','snowline','freezing','tground','snowWater','snowDensity','midcloud','highcloud','tsnow'}
SURFACE = CORE | {'winddir', 'gust', 'rh2', 'visibility', 'ww', 'ptype','orog','ps','u10','v10',
    'lowcloud', 'midcloud', 'highcloud', 'tground', 'ground', 'snowdepth', 'snowWater','snowDensity','snowWaterTotal','snowGspTotal','snowConTotal','u100','v100',
    'tmin', 'tmax', 'tsnow', 'snowline', 'freezing', 'mlcape', 'mlcin',
    'cape', 'cin', 'mucape', 'mucin', 'pwat', 'convTotal', 'solarTotal',
    'cloudbase', 'cloudtop', 'deepcloudtop', 's01', 's03', 's06', 'srh01',
    'srh03', 'lcl', 'lfc', 'el', 'dcape', 'thetae', 'lapse', 'lapse7',
    't850', 't700', 't500', 'rh850', 'rh700', 'rh500', 'z850', 'z700', 'z500',
    'u850', 'v850', 'u700', 'v700', 'u500', 'v500', 'snownew', 'wind100',
    'sunhours', 'uv', 'pop', 'li', 'stp', 'scp', 'ship', 'hail', 'downburst','gfsInstantPtype','gfsIntervalFlags','gfsFrozenPercent','gfsPrecipRate'} | {
    f'{field}{level}' for field in ('t','rh','z','u','v')
    for level in (1000,975,950,925,900,850,800,700,600,500,400,300,250,200,150,100)}

# The phase diagnosis needs the lower atmosphere at forecast validity time,
# not the current expert-profile horizon. Keep only the original low-level
# thermal/height/humidity fields beyond that cutoff; no new model downloads,
# no higher-level/wind profiles, no derived phase or fictitious levels.
LONG_PHASE_MODELS = {'IFS','AIFS','AIFS-ENS Control','GFS'}
PHASE_PROFILE = {f'{field}{level}' for field in ('t','rh','z')
                 for level in (975,950,925,900,850)}

class PointTiles:
    def __init__(self, output, model, run, generated, hours, size=24, extrema=None, required=None, quick=False, profile_horizon=None):
        self.output=Path(output); self.output.mkdir(parents=True, exist_ok=True)
        self.meta=dict(schema=3,model=model,run=run,generated=generated,hours=hours,
                       tileSize=size,scales={},frames={},extremaWindowHours=extrema)
        self.temp=tempfile.TemporaryDirectory(prefix='weather-point-')
        self.required=CORE if required is None else set(required)
        self.keys=set()
        self.quick = quick
        self.profile_horizon = profile_horizon
        if profile_horizon is not None:
            if not isinstance(profile_horizon,int) or profile_horizon<0:raise ValueError('Invalid point profile horizon')
            self.meta['profileHorizonHours']=profile_horizon

    def add(self, grid, hour, packed, scales):
        if self.meta.get('grid',grid)!=grid: raise ValueError('Point grid changed')
        self.meta['grid']=grid
        if not self.required<=packed.keys(): raise ValueError('Missing point core field')
        shape=(grid['ny'],grid['nx']); arrays={}
        for k in SURFACE & packed.keys():
            # Keep lower-level phase evidence at its exact validity time in the
            # long-range products. ICON retains its native WW/SWE route and
            # existing payload budget (some ICON-EU snapshots are near cap).
            # The full expert profile still expires at the existing cutoff.
            if (self.profile_horizon is not None and hour>self.profile_horizon
                and k not in ('u100','v100')
                and not (self.meta['model'] in LONG_PHASE_MODELS and k in PHASE_PROFILE)
                and re.fullmatch(r'(?:t|rh|z|u|v)\d{3,4}',k)):continue
            raw=base64.b64decode(packed[k],validate=True)
            if len(raw)!=shape[0]*shape[1]*2: raise ValueError(f'Wrong point field shape {k}')
            a=np.frombuffer(raw,dtype='<i2').reshape(shape)
            if not np.any(a!=grid['missing']):
                if k in self.required: raise ValueError(f'Empty point field {k}')
                continue
            scale=scales.get(k,grid['scale'])
            if k in self.meta['scales'] and self.meta['scales'][k]!=scale: raise ValueError('Point scale changed')
            self.meta['scales'][k]=scale; arrays[k]=a
        self.meta['frames'][str(hour)]=sorted(arrays)
        size=self.meta['tileSize']
        for y in range(0,shape[0],size):
            for x in range(0,shape[1],size):
                key=f'{x//size}-{y//size}'; self.keys.add(key)
                frame={k:base64.b64encode(v[y:y+size,x:x+size].tobytes()).decode('ascii') for k,v in arrays.items()}
                with open(Path(self.temp.name)/(key+'.jsonl'),'a') as stream:
                    stream.write(json.dumps([hour,frame],separators=(',',':'))+'\n')

    def finish(self):
        if set(self.meta['frames'])!={str(h) for h in self.meta['hours']}: raise ValueError('Incomplete point forecast')
        quick_dir = self.output/'quick'
        qhours = self.meta['hours'][:13]
        if self.quick:
            quick_dir.mkdir(exist_ok=True)
            # Retain the same D2 solid-water sums in the early location packet.
            # Other models and their existing quick payloads are unchanged.
            quick_fields = QUICK | ({'snowGspTotal','snowConTotal'} if self.meta['model']=='ICON-D2' else set())
            qframes = {str(h): sorted(quick_fields & set(self.meta['frames'][str(h)])) for h in qhours}
            qmeta = {**self.meta, 'hours': qhours, 'frames': qframes, 'scales': {k:v for k,v in self.meta['scales'].items() if k in quick_fields}, 'quick': True}
            # Quick packets deliberately omit optional detailed GFS evidence.
            qmeta.pop('gfsPhaseSupport',None)
        for key in sorted(self.keys):
            with open(Path(self.temp.name)/(key+'.jsonl')) as stream: frames=dict(json.loads(line) for line in stream)
            packet=dict(schema=3,run=self.meta['run'],generated=self.meta['generated'],key=key,frames=frames)
            with gzip.open(self.output/f'point-{key}.json.gz','wt',compresslevel=5) as stream: json.dump(packet,stream,separators=(',',':'))
            if self.quick:
                qpacket = {**packet, 'frames': {str(h): {k:frames[h][k] for k in qframes[str(h)]} for h in qhours}}
                with gzip.open(quick_dir/f'point-{key}.json.gz','wt',compresslevel=5) as stream: json.dump(qpacket,stream,separators=(',',':'))
        if self.quick: (quick_dir/'point-index.json').write_text(json.dumps(qmeta,separators=(',',':')))
        (self.output/'point-index.json').write_text(json.dumps(self.meta,separators=(',',':')))
        self.temp.cleanup()


