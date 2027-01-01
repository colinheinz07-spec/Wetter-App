"""Independent model maps; one compressed file per field/lead.

The map snapshot is a rolling generated product, not source code or an archive.
Rectangular source grids are preserved. ICON v1 is mapped from its native
triangular grid to the established rectangular delivery schema and explicitly
labelled. Temporal interpolation is never used.
"""
import argparse
import time
import urllib.error
import datetime as dt
import gzip
import http.client
import json
import re
import runpy
import shutil
from pathlib import Path
import numpy as np

HERE=Path(__file__).parent
PRODUCTS=('icon-d2','icon-eu','ifs','ifs-short','aifs','aifs-ens-control','gfs')
CORE={'temp2','dew','wind','slp','cloud','rainTotal'}
GERMANY=(3.8,16.7,46.3,55.8)
DIAGNOSTICS=runpy.run_path(str(HERE/'severe-indices.py'))['add_diagnostics']
# Keep the existing hourly location packet small. A parallel three-hour
# packet serves the long horizon using the exact same processed map inputs.
GFS_DE_EXTENDED_HOURS=tuple(range(0,385,3))
GFS_DE_EXTENDED_FIELDS=CORE|{'gust','winddir','rh2','ptype','snowdepth','snowWaterTotal','snowline','freezing','tground','gfsInstantPtype','gfsIntervalFlags','gfsFrozenPercent','gfsPrecipRate'}
# Sparse native IFS snow event endpoint product, independent of the legacy
# forecast packet cadence. No new source or map requests.
IFS_SNOW_EVENT_FIELDS={'temp2','rainTotal','snowWaterTotal'}
IFS_SNOW_EVENT_LIMIT=8*1024*1024
IFS_SNOW_EVENT_TILE_LIMIT=256*1024



def germany_hours(model):
    if model=='icon-d2':return list(range(49))
    if model=='icon-eu':return list(range(79))+list(range(81,121,3))
    if model=='gfs':return list(range(121))+list(range(123,385,3))
    if model=='ifs':return list(range(0,145,3))+list(range(150,361,6))
    if model=='ifs-short':return list(range(0,91,3))
    return list(range(0,361,6))

class Maps:
    def __init__(self,root,model,run,hours,points=True,core_hours=None,point_hours=None,extended_points=False):
        self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True)
        self.meta=dict(schema=2,profileVersion=3,pointProfileHorizonHours=36,model=model,run=run,generated=dt.datetime.now(dt.timezone.utc).isoformat(),hours=hours,frames={},scales={},derivedFields={})
        self.core_hours=set(hours if core_hours is None else core_hours)
        self.meta['coreHours']=[h for h in hours if h in self.core_hours]
        point_hours=hours if point_hours is None else point_hours
        self.point_hours=set(point_hours)
        self.points=runpy.run_path(str(HERE/'native-point.py'))['PointTiles'](self.root,model,run,self.meta['generated'],point_hours,extrema=6 if model.startswith('ICON-') else None,profile_horizon=36) if points else None
        self.extended_points=None
        self.snow_event_points=None
        self.snow_event_hours=()
        self.d2_snow_ledger=None
        if extended_points:
            if model!='GFS' or not set(GFS_DE_EXTENDED_HOURS)<=set(hours):
                raise ValueError('GFS DE extended point product requires every three-hour step through +384')
            tile_writer=runpy.run_path(str(HERE/'native-point.py'))['PointTiles']
            self.extended_points=tile_writer(self.root/'extended',model,run,self.meta['generated'],list(GFS_DE_EXTENDED_HOURS),size=12)
            self.meta['extendedPointHorizonHours']=GFS_DE_EXTENDED_HOURS[-1]

    def set_gfs_phase_basis(self,basis):
        if self.meta['model']!='GFS' or basis!='gfs-category-legacy-unbound-v0':
            raise ValueError('Invalid GFS phase provenance')
        self.meta['ptypeBasis']=basis
        for points in (self.points,self.extended_points):
            if points:points.meta['ptypeBasis']=basis

    def set_gfs_phase_support(self,make_meta,intervals):
        if self.meta['model']!='GFS':raise ValueError('Not GFS')
        for meta in (self.meta,*(p.meta for p in (self.points,self.extended_points) if p)):
            evidence=make_meta(meta,intervals)
            if evidence:meta['gfsPhaseSupport']=evidence

    def enable_ifs_snow_event_points(self,source,step,hours):
        """Optional compact point evidence from already packed native IFS fields.

        Only original 3h leads. Existing map and hourly/6h point products
        remain untouched. Entire optional evidence omitted on any failure.
        """
        native=tuple(h for h in hours if h<=144)
        if self.meta['model']!='IFS' or source not in ('ifs-de','ifs-short-de','ifs-fallback-de','ifs-short-fallback-de') or step not in (.1,.25) or len(native)<2 or native!=tuple(range(0,native[-1]+1,3)):
            return
        self.snow_event_hours=native
        try:
            writer=runpy.run_path(str(HERE/'native-point.py'))['PointTiles']
            self.snow_event_points=writer(self.root/'snow-event', 'IFS',self.meta['run'],self.meta['generated'],list(native),required=IFS_SNOW_EVENT_FIELDS)
            self.snow_event_points.meta.update(product='regional-ifs-snow-ledger-v1',sourceProduct=source,sourceResolutionDegrees=step,sourceMapSchema=2,packing='int16-nearest',sourceMapGenerated=self.meta['generated'])
        except Exception as error:self.disable_ifs_snow_event_points(error)

    def disable_ifs_snow_event_points(self,error):
        if self.snow_event_points:
            writer=self.snow_event_points
            self.snow_event_points=None
            writer.temp.cleanup()
            shutil.rmtree(writer.output,ignore_errors=True)
        self.meta.pop('snowEventLedger',None)
        print('Optional regional IFS snow evidence unavailable: '+type(error).__name__,flush=True)

    def add_ifs_snow_event_points(self,grid,h,frame,scales):
        if self.snow_event_points and h in self.snow_event_hours:
            try:
                writer=self.snow_event_points
                if abs(grid['step']-writer.meta['sourceResolutionDegrees'])>1e-8:raise ValueError('Snow source grid resolution changed')
                writer.add(grid,h,{k:frame[k] for k in IFS_SNOW_EVENT_FIELDS if k in frame},scales)
            except Exception as error:self.disable_ifs_snow_event_points(error)

    def finish_ifs_snow_event_points(self):
        if not self.snow_event_points:return
        try:
            writer=self.snow_event_points;writer.finish()
            files=list(writer.output.glob('point-*.json.gz'));size=sum(p.stat().st_size for p in files)+(writer.output/'point-index.json').stat().st_size
            if not files or size>IFS_SNOW_EVENT_LIMIT or max(p.stat().st_size for p in files)>IFS_SNOW_EVENT_TILE_LIMIT:raise ValueError('Snow evidence exceeds optional payload budget')
            self.meta['snowEventLedger']={'schema':1,'product':'regional-ifs-snow-ledger-v1','path':'snow-event/point-index.json','sourceProduct':writer.meta['sourceProduct'],'sourceResolutionDegrees':writer.meta['sourceResolutionDegrees'],'sourceMapGenerated':self.meta['generated'],'hours':list(self.snow_event_hours),'tileSize':writer.meta['tileSize'],'compressedBytes':size}
        except Exception as error:self.disable_ifs_snow_event_points(error)

    def enable_d2_snow_ledger(self):
        try:
            self.d2_snow_ledger=runpy.run_path(str(HERE/'native-d2-snow-ledger.py'))['D2SnowLedger'](self.root,self.meta)
        except Exception as error:self.disable_d2_snow_ledger(error)

    def disable_d2_snow_ledger(self,error):
        ledger=self.d2_snow_ledger;self.d2_snow_ledger=None
        if ledger:
            ledger.close()
            shutil.rmtree(self.root/'snow-event',ignore_errors=True)
        self.meta.pop('snowEventLedger',None)
        print('Optional regional D2 snow evidence unavailable: '+type(error).__name__,flush=True)

    def finish_d2_snow_ledger(self):
        if self.d2_snow_ledger:
            try:
                self.d2_snow_ledger.finish()
                self.d2_snow_ledger.close();self.d2_snow_ledger=None
            except Exception as error:self.disable_d2_snow_ledger(error)

    def record_icon_source_grid(self, provenance):
        """Add remap provenance to both map and point manifests, not packet shapes."""
        if provenance is None:
            return  # Historical rectangular ICON data is not a remap.
        if self.meta['model'] not in ('ICON-D2','ICON-EU'):
            raise ValueError('ICON remap provenance for another model')
        if not isinstance(provenance,dict):
            raise ValueError('Missing ICON source-grid provenance')
        if (provenance.get('type')!='unstructured_grid' or
                not isinstance(provenance.get('uuid'),str) or
                not re.fullmatch(r'[0-9a-f]{32}',provenance['uuid']) or
                provenance.get('mapping')!='nearest-cell-center'):
            raise ValueError('Invalid ICON source-grid remap provenance')
        distance=provenance.get('maxDistanceKm')
        if type(distance) not in (int,float) or not np.isfinite(distance) or distance<=0:
            raise ValueError('Invalid ICON mapping distance')
        self.meta['sourceGrid']=dict(provenance)
        if self.points:self.points.meta['sourceGrid']=dict(provenance)

    def add(self,grid,h,frame,scales):
        if self.meta.get('grid',grid)!=grid:raise ValueError('Changing grid')
        self.meta['grid']=grid
        if h in self.core_hours and not CORE<=frame.keys():raise ValueError(f'Incomplete core map +{h}')
        if grid['nx']*grid['ny']>2000000:raise ValueError('Unexpected grid size')
        import base64
        expected=grid['nx']*grid['ny']*2
        original=set(frame)
        frame,scales=DIAGNOSTICS(grid,frame,scales)
        derived=sorted(set(frame)-original)
        self.meta['derivedFields'][str(h)]=derived
        if self.points:self.points.meta.setdefault('derivedFields',{})[str(h)]=derived
        # Theta-e (Bolton) derived from the same native 850-hPa T/RH cell.
        if 't850' in frame and 'rh850' in frame:
            def unpack(field):
                a=np.frombuffer(base64.b64decode(frame[field],validate=True),dtype='<i2')
                return np.where(a==grid['missing'],np.nan,a*scales.get(field,grid['scale']))
            t=unpack('t850');rh=unpack('rh850')
            with np.errstate(invalid='ignore',divide='ignore',over='ignore'):
                e=6.112*np.exp(17.67*t/(t+243.5))*rh/100
                q=.622*e/(850-e)
                a=np.log(e/6.112);td=243.5*a/(17.67-a)+273.15;tk=t+273.15
                tl=1/(1/(td-56)+np.log(tk/td)/800)+56
                theta_l=tk*(1000/(850-e))**(2/7)*(tk/tl)**(.28*q)
                te=theta_l*np.exp((3036/tl-1.78)*q*(1+.448*q))
                te=np.where((rh>0)&(rh<=100)&(e<850)&(te>0)&(te<1000),te,np.nan)
            frame={**frame,'thetae':runpy.run_path(str(HERE/'ingest-icon.py'))['pack'](te,.1)}
        available=[]
        for field,packed in sorted(frame.items()):
            if not field.isalnum():raise ValueError('Invalid field name')
            raw=base64.b64decode(packed,validate=True)
            if len(raw)!=expected:raise ValueError(f'Wrong shape {field}')
            a=np.frombuffer(raw,dtype='<i2')
            if not np.any(a!=grid['missing']):
                if field in CORE:raise ValueError(f'Empty core {field}')
                continue
            scale=scales.get(field,grid['scale'])
            if field in self.meta['scales'] and self.meta['scales'][field]!=scale:raise ValueError('Changing scale')
            self.meta['scales'][field]=scale
            # Separate fields keep the mobile download proportional to the selected layer.
            packet=dict(schema=2,run=self.meta['run'],generated=self.meta['generated'],hour=h,field=field,values=packed)
            path=self.root/f'{h}-{field}.json.gz'
            written=False
            if self.d2_snow_ledger and field in ('snowConTotal','snowGspTotal','temp2','ww','rainTotal','tground'):
                try:
                    self.d2_snow_ledger.write(path,packet);written=True
                except Exception as error:self.disable_d2_snow_ledger(error)
            if not written:
                with gzip.open(path,'wt',compresslevel=5) as f:json.dump(packet,f,separators=(',',':'))
            available.append(field)
        self.meta['frames'][str(h)]=available
        if not available:raise ValueError(f'Empty map +{h}')
        if self.points and h in self.point_hours:self.points.add(grid,h,{k:frame[k] for k in available},self.meta['scales'])
        self.add_extended_points(grid,h,{k:frame[k] for k in available},self.meta['scales'])
        self.add_ifs_snow_event_points(grid,h,{k:frame[k] for k in available},self.meta['scales'])
        if self.d2_snow_ledger:
            try:self.d2_snow_ledger.add(grid,h,{k:frame[k] for k in available},self.meta['scales'])
            except Exception as error:self.disable_d2_snow_ledger(error)
    def add_extended_points(self,grid,h,frame,scales):
        if self.extended_points and h in GFS_DE_EXTENDED_HOURS:
            self.extended_points.add(grid,h,{k:frame[k] for k in frame if k in GFS_DE_EXTENDED_FIELDS},scales)

    def finish(self):
        if set(self.meta['frames'])!={str(h) for h in self.meta['hours']}:raise ValueError('Missing map step')
        self.finish_ifs_snow_event_points()
        self.finish_d2_snow_ledger()
        (self.root/'index.json').write_text(json.dumps(self.meta,separators=(',',':')))
        if self.points:self.points.finish()
        if self.extended_points:self.extended_points.finish()

def ecmwf_native_index_source(get, url):
    primary='https://data.ecmwf.int/forecasts/'
    if not url.startswith(primary):
        raise ValueError('Unexpected ECMWF native source')
    suffix=url[len(primary):]
    mirrors=('https://storage.googleapis.com/ecmwf-open-data/',
             'https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com/')
    transient=(408,500,502,503,504)
    unavailable=[]; missing=[]
    for base in (url, *(host+suffix for host in mirrors)):
        try:
            return base, get(base+'.index')
        except urllib.error.HTTPError as error:
            # Official mirrors may publish earlier, but never bypass an
            # explicit rate limit, access denial or Retry-After instruction.
            if (error.headers and error.headers.get('Retry-After')) or error.code not in (404,)+transient:
                raise
            (missing if error.code==404 else unavailable).append(error)
        except (OSError,http.client.IncompleteRead) as error:
            unavailable.append(error)
    if unavailable:
        # Only index acquisition failed here, before any candidate is decoded.
        # Exit 75 permits the existing independent 0.25-degree inventory check;
        # no guessed data and no bypass of a blocked HTTP response above.
        raise IFSCyclePending('0.1 degree IFS index not verifiable on official sources; fallback may be checked') from unavailable[-1]
    raise missing[-1]


def ecmwf_high_index(api,run,h):
    # Keep offsets paired with the exact source whose index supplied them.
    base=api['file_base'](run,h).replace('/0p25/','/0p1/')
    rows=[]
    for suffix in ('sfc','pl'):
        url,body=ecmwf_native_index_source(api['get'],base+'-'+suffix)
        rows.extend({**json.loads(line),'_base':url} for line in body.splitlines() if line.strip())
    return rows

def global_grid(step,bounds=(-25,42,34,71)):
    # Exact subset of the published regular lat/lon grid.
    west,east,south,north=bounds
    x=np.arange(np.floor(west/step),np.ceil(east/step)+1)*step
    y=np.arange(np.floor(south/step),np.ceil(north/step)+1)*step
    grid=dict(west=float(x[0]),south=float(y[0]),step=step,nx=len(x),ny=len(y),scale=.1,missing=-32768)
    return x,y,grid

# Freshness budgets match the operational watch thresholds for exposed maps.
MAX_AGE_HOURS={'icon-d2':10,'icon-eu':12,'ifs':19,'ifs-short':16,'gfs':16,'aifs':16,'aifs-ens-control':16}
GFS_CORE_INDEX=('TMP:2 m above ground','DPT:2 m above ground','PRMSL:mean sea level',
                'UGRD:10 m above ground','VGRD:10 m above ground','TCDC:entire atmosphere','APCP:surface')

def publishable_cycle(run, previous, model, now=None, *, smoke=False, minimum=None):
    now=now or dt.datetime.now(dt.timezone.utc)
    # A two-frame PR transport/decoder test may use recent archived source bytes.
    # Full producers always retain the strict live freshness and regression gates.
    budget=48 if smoke else MAX_AGE_HOURS[model]
    if run.utcoffset() is None or run>now or now-run>dt.timedelta(hours=budget):
        raise ValueError(f'{model}: native map candidate unavailable or stale: {run.isoformat()}')
    if minimum:
        floor=dt.datetime.fromisoformat(minimum)
        if floor.utcoffset()!=dt.timedelta(0) or floor>now or run<floor:
            raise ValueError(f'{model}: native catch-up candidate precedes required cycle {minimum}')
    if previous:
        older=dt.datetime.fromisoformat(previous)
        if older.utcoffset() is None or older>now:
            raise ValueError('Invalid previous native map cycle')
        if run<=older:
            print('No newer complete model run')
            return False
    return True


def choose_native_gfs(api, hours, now=None):
    now=now or dt.datetime.now(dt.timezone.utc)
    base=now.replace(hour=now.hour//6*6,minute=0,second=0,microsecond=0)
    # Check both early weather and the actual declared terminal lead.
    for lag in (0,6,12,18):
        run=base-dt.timedelta(hours=lag)
        if now-run>dt.timedelta(hours=MAX_AGE_HOURS['gfs']):break
        try:
            probes=(h for h in hours if h>=6)
            leads=sorted({next(probes),hours[-1]})
            for h in leads:
                url=f"{api['BUCKET']}/gfs.{run:%Y%m%d}/{run:%H}/atmos/{api['filename'](run,h)}.idx"
                inv=api['get'](url)
                if not all(token.encode() in inv for token in GFS_CORE_INDEX):break
            else:
                return run
        except (OSError,ValueError) as error:
            print(f'GFS candidate {run.isoformat()}: {error}',flush=True)
    raise RuntimeError('No fresh GFS cycle with complete early and final core inventory')


class IFSCyclePending(RuntimeError):
    """The required new cycle inventory is not yet available."""

def choose_ready_native_ifs(api, hours, previous=None, minimum=None, *, smoke=False,
                            now=None, wait=time.sleep):
    """Retry inventories only; decode GRIB ranges once a complete cycle is ready."""
    clock = now or (lambda: dt.datetime.now(dt.timezone.utc))
    floor = dt.datetime.fromisoformat(minimum) if minimum else None
    prior = dt.datetime.fromisoformat(previous) if previous else None
    for name,value in (('minimum',floor),('previous',prior)):
        if value is not None and (value.utcoffset()!=dt.timedelta(0) or value>clock()):
            raise ValueError(f'Invalid {name} native IFS cycle')
    versioned = api['frame'].__globals__
    load_index = versioned['index']
    cache = {}

    def index(run, hour):
        key = (run,hour)
        if key not in cache:
            rows = load_index(run,hour)
            fields = {spec[0] for _,spec in api['selected'](rows)}
            required = api['CORE'] - ({'rainTotal'} if hour==0 else set())
            if not required<=fields:
                return None  # incomplete inventories must be read freshly on a retry
            cache[key] = rows
        return cache[key]

    for delay in ((0,) if smoke else (0,60,120)):
        if delay:
            wait(delay)
        current = clock()
        base = current.replace(hour=current.hour//12*12,minute=0,second=0,microsecond=0)
        if prior is not None and prior==base and (floor is None or prior>=floor) and current-prior<=dt.timedelta(hours=MAX_AGE_HOURS['ifs']):
            return prior
        for lag in (0,12,24,36,48):
            run = base-dt.timedelta(hours=lag)
            if current-run>dt.timedelta(hours=48 if smoke else MAX_AGE_HOURS['ifs']):
                break
            if floor is not None and run<floor:
                break
            if prior is not None and run<=prior:
                continue  # never fetch or re-import an already published cycle
            # Verify last then first, to fail fast on cycles still uploading.
            ordered = list(dict.fromkeys((hours[-1],hours[0],*(hours[:2] if smoke else hours))))
            for hour in ordered:
                try:
                    valid = index(run,hour) is not None
                except IFSCyclePending:
                    if not smoke:raise
                    print(f'IFS smoke source unverified: {run.isoformat()} +{hour} h; checking recent archive',flush=True)
                    # A PR decoder smoke may prove a recent *actual* archived
                    # cycle instead of aborting before it reads any GRIB bytes.
                    # Production selection and its minimum/freshness stay strict.
                    valid = False
                except urllib.error.HTTPError as error:
                    if error.headers and error.headers.get('Retry-After'):raise
                    if error.code!=404 and not (smoke and
                        error.code in (408,500,502,503,504)):
                        raise
                    if error.code!=404:print(f'IFS smoke source HTTP {error.code}: {run.isoformat()} +{hour} h; checking recent archive',flush=True)
                    valid = False
                except OSError:
                    if not smoke:raise
                    print(f'IFS smoke source transport unavailable: {run.isoformat()} +{hour} h; checking recent archive',flush=True)
                    valid = False
                if not valid:
                    print(f'IFS native inventory pending: {run.isoformat()} +{hour} h',flush=True)
                    break
            else:
                versioned['index'] = index
                return run
    if prior is not None and (floor is None or prior>=floor) and clock()-prior<=dt.timedelta(hours=MAX_AGE_HOURS['ifs']):
        return prior
    raise IFSCyclePending('No fresh IFS native cycle with complete inventories after bounded checks')


def choose_ready_native_ifs_short(api, germany, previous=None, previous_lead=None,
                                  minimum=None, *, smoke=False, now=None):
    """Choose one complete 06/18 UTC inventory; never touch a long-run branch."""
    current = now or dt.datetime.now(dt.timezone.utc)
    floor = dt.datetime.fromisoformat(minimum) if minimum else None
    prior = dt.datetime.fromisoformat(previous) if previous else None
    for name,value in (('minimum',floor),('previous',prior)):
        if value is not None and (value.utcoffset()!=dt.timedelta(0) or value>current):
            raise ValueError(f'Invalid {name} native short IFS cycle')
    versioned = api['frame'].__globals__
    load_index = versioned['index']
    cache = {}

    def index(run,hour):
        key = (run,hour)
        if key not in cache:
            rows = load_index(run,hour)
            fields = {spec[0] for _,spec in api['selected'](rows)}
            required = api['CORE'] - ({'rainTotal'} if hour==0 else set())
            if not required<=fields:
                return None
            cache[key] = rows
        return cache[key]

    base = current.replace(hour=current.hour//6*6,minute=0,second=0,microsecond=0)
    # Restrict the extension to the existing Germany crop. Global payload and
    # location-tile cadence remain unchanged until measured separately.
    terminal = 144 if germany else 90
    min_lead = 90
    prior_lead = previous_lead if previous_lead is not None else min_lead
    step = 3 if germany else 6
    for lag in (0,6,12,18,24,30,36,42,48):
        run = base-dt.timedelta(hours=lag)
        if current-run>dt.timedelta(hours=48 if smoke else MAX_AGE_HOURS['ifs-short']):
            break
        if floor is not None and run<floor or prior is not None and run<prior:
            break
        if run.hour not in (6,18):
            continue
        if run==prior and prior_lead>=terminal:
            continue
        hours = list(range(0,terminal+1,step))

        def available(hour):
            try:
                valid = index(run,hour) is not None
            except IFSCyclePending:
                if not smoke:raise
                print(f'IFS short smoke source unverified: {run.isoformat()} +{hour} h; checking recent archive',flush=True)
                valid = False
            except urllib.error.HTTPError as error:
                if error.headers and error.headers.get('Retry-After'):raise
                if error.code!=404 and not (smoke and
                    error.code in (408,500,502,503,504)):
                    raise  # production never publishes on unknown transport
                if error.code!=404:print(f'IFS short smoke source HTTP {error.code}: {run.isoformat()} +{hour} h; checking recent archive',flush=True)
                valid = False
            except OSError:
                if not smoke:raise
                print(f'IFS short smoke source transport unavailable: {run.isoformat()} +{hour} h; checking recent archive',flush=True)
                valid = False
            if not valid:
                print(f'IFS short inventory pending: {run.isoformat()} +{hour} h',flush=True)
            return valid

        # Probe one sentinel to avoid polling many early indexes on a young
        # run. Its successful inventory is cached, then used in the prefix.
        if not available(min_lead):
            continue
        if smoke:
            if (run!=prior or min_lead>prior_lead) and all(available(hour) for hour in hours[:2]):
                versioned['index'] = index
                return run,[hour for hour in hours if hour<=min_lead]
            continue
        complete = []
        for hour in hours:
            if not available(hour):
                break
            complete.append(hour)
        if complete and complete[-1]>=min_lead and (
                run!=prior or complete[-1]>prior_lead):
            versioned['index'] = index
            return run,complete
    if prior is not None and (floor is None or prior>=floor) and current-prior<=dt.timedelta(hours=MAX_AGE_HOURS['ifs-short']):
        return prior,None
    raise IFSCyclePending('No fresh IFS short cycle with a complete supported inventory')


def main():
    p=argparse.ArgumentParser();p.add_argument('--model',choices=PRODUCTS,required=True);p.add_argument('--output',required=True);p.add_argument('--max-steps',type=int);p.add_argument('--germany',action='store_true');p.add_argument('--previous-run');p.add_argument('--minimum-run');p.add_argument('--previous-lead',type=int);p.add_argument('--ifs-fallback',action='store_true');args=p.parse_args()
    if args.ifs_fallback and args.model not in ('ifs','ifs-short'):p.error('--ifs-fallback requires --model ifs or ifs-short')
    if args.max_steps is not None and (args.max_steps!=2 or args.minimum_run):p.error('only a two-step smoke test may limit source steps')
    model=args.model
    if model.startswith('icon-'):
        api=runpy.run_path(str(HERE/'ingest-icon.py'))
        cfg=api['MODELS'][model];hours=germany_hours(model) if args.germany else cfg['hours']
        stamp,offers=api['choose_run'](model,hours)
        core_hours=hours
        if args.germany:
            cfg['bounds']=GERMANY
            # Wind is published hourly even after the common ICON-EU cadence changes.
            if model=='icon-eu':hours=sorted(set(hours)|{h for h in range(79,121) if all((stamp,h) in offers[v] for v in ('u_10m','v_10m'))})
        if args.max_steps:hours=hours[:args.max_steps]
        cfg['hours']=hours
        run=dt.datetime.strptime(stamp,'%Y%m%d%H').replace(tzinfo=dt.timezone.utc)
        if not publishable_cycle(run,args.previous_run,model,smoke=bool(args.max_steps),minimum=args.minimum_run):return
        writer=Maps(args.output,cfg['name'],run.isoformat(),hours,points=not args.germany,core_hours=core_hours)
        if args.germany and model=='icon-d2' and not args.max_steps:writer.enable_d2_snow_ledger()
        generated=api['model_data'](model,(stamp,offers),native=True,sink=writer.add,core_hours=core_hours)
        writer.record_icon_source_grid(generated.get('sourceGrid'))
    else:
        gfs=model=='gfs'
        api=(runpy.run_path(str(HERE/'ingest-gfs.py')) if gfs else
             runpy.run_path(str(HERE/'ecmwf-transport.py'))['load_ingester']())
        step=.1 if model in ('ifs','ifs-short') and not args.ifs_fallback else .25
        x,y,grid=global_grid(step,GERMANY if args.germany else (-25,42,34,71))
        ns=api['frame'].__globals__
        ns.update(X=x,Y=y,GRID=grid,NATIVE_STEP=step)
        if gfs:
            hours=germany_hours(model) if args.germany else api['HOURS'];run=choose_native_gfs(api,hours);name='GFS'
        else:
            product='ifs' if model=='ifs-short' else model
            ns['PRODUCT']=product
            hours=list(range(0,91,6)) if model=='ifs-short' else list(range(0,241,6)) if model=='ifs' else list(range(0,361,6))
            if args.germany:hours=germany_hours(model)
            if step==.1:
                ns['index']=lambda run,h:ecmwf_high_index(api,run,h)
            if model=='ifs':
                run=choose_ready_native_ifs(api,hours,args.previous_run,args.minimum_run,
                                            smoke=bool(args.max_steps))
            elif model=='ifs-short':
                run,hours=choose_ready_native_ifs_short(api,args.germany,args.previous_run,args.previous_lead,
                                                       args.minimum_run,smoke=bool(args.max_steps))
                if not hours:return
            else:
                run=api['choose_run'](False,hours)
            name=api['PRODUCTS'][product][3]
        if args.max_steps:hours=hours[:args.max_steps]
        prior=args.previous_run
        # The short selector already verified same-cycle horizon growth, never
        # accept equal-run shortcuts for the other model families or long IFS.
        if model=='ifs-short' and prior and run==dt.datetime.fromisoformat(prior):prior=None
        if not publishable_cycle(run,prior,model,smoke=bool(args.max_steps),minimum=args.minimum_run):return
        # Small hourly GFS location tiles supply real hourly rain even when
        # regional hourly packets are unavailable; no coarse time interpolation.
        hourly_points=gfs and args.germany
        writer=Maps(args.output,name,run.isoformat(),hours,points=not args.germany or hourly_points,point_hours=[h for h in hours if h<=120] if hourly_points else None,extended_points=hourly_points and not args.max_steps)
        if args.germany and model in ('ifs','ifs-short') and not args.max_steps:
            writer.enable_ifs_snow_event_points(model+('-fallback' if args.ifs_fallback else '')+'-de',step,hours)
        if gfs:writer.set_gfs_phase_basis(api['GFS_PHASE_BASIS'])
        if args.ifs_fallback:
            provenance=dict(sourceProduct=model+'-fallback'+('-de' if args.germany else ''),sourceResolutionDegrees=.25)
            writer.meta.update(provenance)
            if writer.points:writer.points.meta.update(provenance)
        previous={}
        for h in hours:
            frame=api['frame'](run,h,previous) if gfs else api['frame'](run,h)[1]
            writer.add(grid,h,frame,api['SCALES'])
        if gfs:writer.set_gfs_phase_support(api['phase_support_meta'],api['GFS_PHASE_WINDOWS'])
        # Bind the optional interval-support metadata to this same map snapshot.
        # It changes neither gust values nor the existing warning calculation.
        if args.germany and model=='ifs' and not args.ifs_fallback and not args.max_steps:
            evidence=ns.get('GUST_INTERVAL_PROOF',{})
            verified={str(h):evidence[h] for h in hours if h in evidence and 'gust' in writer.meta['frames'].get(str(h),[])}
            if verified:writer.meta['gustIntervalProof']={'schema':1,'product':'ifs-native-10m-maximum-v1','run':writer.meta['run'],'generated':writer.meta['generated'],'intervals':verified}
    writer.finish()
if __name__=='__main__':
    try:main()
    except IFSCyclePending as error:
        print(str(error),flush=True)
        raise SystemExit(75) from error



