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

MASS_FIELDS = ('rainTotal', 'snowGspTotal', 'snowConTotal')

def native_interval_mass(previous, current):
    """Preserve exact native hourly mass where endpoint quantization would
    contradict the precipitation ledger or lose trace precipitation.

    No extrapolation, no density or phase inference, no source corrections.
    Raw negative component deltas or impossible water balances remain absent.
    """
    if not previous or not all(k in previous and k in current for k in MASS_FIELDS):
        return None
    a, b = [np.asarray(previous[k], dtype=np.float64) for k in MASS_FIELDS], [np.asarray(current[k], dtype=np.float64) for k in MASS_FIELDS]
    if any(v.shape != a[0].shape for v in a+b) or a[0].ndim != 2:
        return None
    rain, gsp, con = [v-u for u,v in zip(a,b)]
    solid=gsp+con
    valid=np.logical_and.reduce([np.isfinite(v)&(v>=0) for v in a+b+[rain,gsp,con,solid]])&(solid<=rain+1e-8)
    packed_a=[np.rint(u/.1) for u in a];packed_b=[np.rint(v/.1) for v in b]
    valid&=np.logical_and.reduce([np.isfinite(v)&(v>=0)&(v<=32767) for v in packed_a+packed_b])
    pt, pg, pc=[(v-u)*.1 for u,v in zip(packed_a,packed_b)]
    ps=pg+pc
    # Keep packed cumulative fields unchanged for existing clients. The
    # optional plane is only an exact interval replacement, never additive.
    needs=valid&((ps>pt+1e-8)|((rain>0)&(rain<.1)&(pt>0)&(ps==0))|((rain>0)&(pt==0)))
    # Float32 is lossless for tested GRIB2 input; refuse values for which it
    # is not exact rather than pretending source precision was preserved.
    with np.errstate(over='ignore',invalid='ignore'):
        water32=rain.astype('<f4');solid32=solid.astype('<f4')
    needs&=(water32.astype(np.float64)==rain)&(solid32.astype(np.float64)==solid)
    return (needs,water32,solid32) if needs.any() else None


def encode_native_mass_tile(mask,water,solid):
    mask=np.asarray(mask,dtype=bool).ravel()
    if not mask.any():return None
    values=np.column_stack((water.ravel()[mask],solid.ravel()[mask])).astype('<f4')
    bitmap=np.packbits(mask,bitorder='little').tobytes()
    shuffled=values.view('u1').reshape(len(values),8).T.tobytes()
    return base64.b64encode(bitmap+shuffled).decode('ascii')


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

    def enable_native_interval_mass(self):
        source=self.meta.get('sourceGrid',{})
        if self.meta['model']!='ICON-D2' or self.meta['hours']!=list(range(len(self.meta['hours']))) or len(self.meta['hours'])>49 or source.get('type')!='unstructured_grid' or source.get('mapping')!='nearest-cell-center' or not re.fullmatch('[a-f0-9]{32}',source.get('uuid','')):
            raise ValueError('Native mass requires original hourly ICON-D2 grid')
        self.meta['nativeIntervalMass']={'schema':1,'codec':'bitmap-f32le-shuffle8','unit':'mm','intervalHours':1,'sourceGridUUID':source['uuid']}

    def add(self, grid, hour, packed, scales, native_mass=None):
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
        if native_mass is not None:
            if 'nativeIntervalMass' not in self.meta or hour<1 or str(hour-1) not in self.meta['frames'] or not all(k in arrays and k in self.meta['frames'][str(hour-1)] and self.meta['scales'].get(k)==.1 for k in MASS_FIELDS) or any(np.asarray(v).shape!=shape for v in native_mass):
                raise ValueError('Invalid native mass interval')
        self.meta['frames'][str(hour)]=sorted(arrays)
        size=self.meta['tileSize']
        for y in range(0,shape[0],size):
            for x in range(0,shape[1],size):
                key=f'{x//size}-{y//size}'; self.keys.add(key)
                frame={k:base64.b64encode(v[y:y+size,x:x+size].tobytes()).decode('ascii') for k,v in arrays.items()}
                with open(Path(self.temp.name)/(key+'.jsonl'),'a') as stream:
                    stream.write(json.dumps([hour,frame],separators=(',',':'))+'\n')
                if native_mass is not None:
                    mass=encode_native_mass_tile(*(v[y:y+size,x:x+size] for v in native_mass))
                    if mass is not None:
                        with open(Path(self.temp.name)/(key+'.mass.jsonl'),'a') as stream:
                            stream.write(json.dumps([hour,mass],separators=(',',':'))+'\n')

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
            if 'nativeIntervalMass' in self.meta:
                mp=Path(self.temp.name)/(key+'.mass.jsonl')
                if mp.exists():
                    with mp.open() as stream: packet['nativeIntervalMassV1']=dict(json.loads(line) for line in stream)
                else:packet['nativeIntervalMassV1']={}
            with gzip.open(self.output/f'point-{key}.json.gz','wt',compresslevel=5) as stream: json.dump(packet,stream,separators=(',',':'))
            if self.quick:
                qpacket = {**packet, 'frames': {str(h): {k:frames[h][k] for k in qframes[str(h)]} for h in qhours}}
                if 'nativeIntervalMassV1' in packet:
                    qpacket['nativeIntervalMassV1']={h:v for h,v in packet['nativeIntervalMassV1'].items() if int(h) in qhours}
                with gzip.open(quick_dir/f'point-{key}.json.gz','wt',compresslevel=5) as stream: json.dump(qpacket,stream,separators=(',',':'))
        if self.quick: (quick_dir/'point-index.json').write_text(json.dumps(qmeta,separators=(',',':')))
        (self.output/'point-index.json').write_text(json.dumps(self.meta,separators=(',',':')))
        self.temp.cleanup()


