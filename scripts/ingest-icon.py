"""Create compact, georeferenced forecast grids from DWD GRIB2 Open Data.

Run with Python, eccodes and numpy. These are derived sample grids, not
native-resolution products. Never publish an incomplete or mixed model run.
"""
import argparse
import base64
import bz2
import concurrent.futures
import contextlib
import threading
import email.utils
import datetime as dt
import json
import os
import re
import runpy
import urllib.error
import tempfile
import time
import urllib.request
from pathlib import Path

import numpy as np

V1 = runpy.run_path(str(Path(__file__).with_name("icon-v1.py")))
ROOT = V1["ROOT"]
MODELS = {
    "icon-d2": dict(name="ICON-D2", hours=list(range(0, 49, 3)), bounds=(3.8, 16.7, 46.3, 55.8), delta=.10),
    "icon-eu": dict(name="ICON-EU", hours=list(range(0, 121, 6)), bounds=(-25, 42, 34, 71), delta=.40),
}
# Source variable names and output units. Accumulation stays in kg/m² = mm.
VARIABLES = ("t_2m", "td_2m", "u_10m", "v_10m", "pmsl", "tot_prec", "clct")
# Optional products: do not invalidate a working base forecast if a field
# is absent from a particular cycle/step. All output uses explicit units.
EXTRA = {"vmax_10m":("gust",3.6,0,.1),"h_snow":("snowdepth",100,0,.1),
         "w_snow":("snowWater",1,0,.1),"rho_snow":("snowDensity",1,0,1),
         "snow_gsp":("snowGspTotal",1,0,.1),"snow_con":("snowConTotal",1,0,.1),
         "cape_ml":("mlcape",1,0,1),"cin_ml":("mlcin",1,0,1),
         "vis":("visibility",.001,0,.1),"tqv":("pwat",1,0,.1),
         "relhum_2m":("rh2",1,0,.1),"clcl":("lowcloud",1,0,.1),
         "clcm":("midcloud",1,0,.1),"clch":("highcloud",1,0,.1),
         "t_g":("tground",1,-273.15,.1),"snowlmt":("snowline",1,0,1),
         "hzerocl":("freezing",1,0,1),"ww":("ww",1,0,1),
         "tmax_2m":("tmax",1,-273.15,.1),"tmin_2m":("tmin",1,-273.15,.1),
         "t_snow":("tsnow",1,-273.15,.1),"t_5cm":("ground",1,-273.15,.1),
         "hbas_con":("cloudbase",1,0,1),"htop_con":("cloudtop",1,0,1),
         "htop_dc":("deepcloudtop",1,0,1),"cape_mu":("mucape",1,0,1),
         "cin_mu":("mucin",1,0,1)}
FILENAME = re.compile(r'href="([^"]*regular-lat-lon_single-level_(\d{10})_(\d{3})[^"]*\.grib2\.bz2)"')
PRESSURE_FILENAME = re.compile(r'href="([^"]*regular-lat-lon_pressure-level_(\d{10})_(\d{3})_(\d+)_.*\.grib2\.bz2)"')
LEVELS=(925,850,700,500,300,250,200)
PRESSURE = {"t":{n:(f"t{n}",1,-273.15) for n in LEVELS},
            "relhum":{n:(f"rh{n}",1,0) for n in LEVELS},
            "fi":{n:(f"z{n}",1/98.0665,0) for n in LEVELS},
            "u":{n:(f"u{n}",1,0) for n in LEVELS},"v":{n:(f"v{n}",1,0) for n in LEVELS}}


def download(url):
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "WetterApp-Prototype/1.0"}), timeout=45) as response:
                return response.read()
        except Exception as exc:
            if isinstance(exc, urllib.error.HTTPError) and exc.code not in (408, 429, 500, 502, 503, 504):
                raise
            if attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))


def listing(model, stamp, variable):
    if variable == 'vis': return {}  # withdrawn for ICON-D2 and ICON-EU
    try:
        return {(stamp,h):url for h,url in V1['inventory'](download,model,variable,stamp).items()}
    except urllib.error.HTTPError as exc:
        if exc.code!=404: raise
        return {}


def pressure_listing(model, stamp, variable, levels=None):
    levels=levels or PRESSURE[variable]
    out={}
    for level in levels:
        try:
            index=V1['inventory'](download,model,variable,stamp,level)
        except urllib.error.HTTPError as exc:
            if exc.code!=404: raise
            continue
        out.update({(stamp,h,level):url for h,url in index.items()})
    return out


def choose_run(model, hours, now=None, source=None, *, eu_hourly=False):
    """Select the newest complete dated initialization; reject partial runs."""
    now = now or dt.datetime.now(dt.timezone.utc)
    # Intermediate EU cycles end at +51 h; only short hourly products opt in.
    cycle=3 if model=='icon-d2' or (model=='icon-eu' and eu_hourly) else 6
    base=now.replace(hour=now.hour//cycle*cycle,minute=0,second=0,microsecond=0)
    by_hour={}
    for lag in range(0,49,cycle):
        candidate=base-dt.timedelta(hours=lag)
        stamp=candidate.strftime('%Y%m%d%H')
        # Existing callers/tests may inject the older hour-keyed inventory.
        key=stamp if source is None else candidate.strftime('%H')
        if key not in by_hour:
            try:
                with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                    by_hour[key]=dict(zip(VARIABLES,pool.map(lambda v:(source or listing)(model,key,v),VARIABLES)))
            except (OSError,ValueError) as exc:
                print(f"{model} {stamp}: directory unavailable: {exc}",flush=True)
                by_hour[key]={}
        offers=by_hour[key]
        required=range(49) if eu_hourly and model=='icon-eu' and candidate.hour%6 and max(hours,default=0)<=48 else hours
        if offers and all((stamp,h) in offers[v] for v in VARIABLES for h in required if not (source is not None and v=='tot_prec' and h==0)):
            print(f'{model}: newest complete initialization {stamp}',flush=True)
            return stamp,offers
    raise RuntimeError(f"No complete recent {model} run available")


def native_axes(model, config):
    """Preserve the previous packet axes as a target, not as the source grid."""
    west,east,south,north=config['bounds']
    if model=='icon-d2':
        x0,y0,step=3.8,46.3,.02
    else:
        x0,y0,step=-23.5,34.,.0625
    def axis(anchor,lo,hi):
        i=max(0,int(np.ceil((lo-anchor)/step-1e-8)))
        j=int(np.floor((hi-anchor)/step+1e-8))
        return anchor+np.arange(i,j+1)*step
    return axis(x0,west,east),axis(y0,south,north)


def make_sampler(model, stamp, x, y):
    return V1['Grid'](download,model,stamp,x,y)


def sample_field(sampler, url, stamp, hour, variable, interval=None, *, level=None, downloader=None):
    return sampler.sample((downloader or download)(url),stamp,hour,interval,
                          wind=variable in ('u','v','u_10m','v_10m'),
                          accumulated=variable in ('tot_prec','snow_gsp','snow_con'),level=level)


def target_grid(config):
    west, east, south, north = config["bounds"]
    delta = config["delta"]
    x = west + np.arange(int(round((east-west)/delta))+1)*delta
    y = south + np.arange(int(round((north-south)/delta))+1)*delta
    return x, y


def sample_grib(blob, x, y, stamp, hour, interval=None):
    import eccodes as ec
    with tempfile.TemporaryFile() as f:
        f.write(bz2.decompress(blob));f.seek(0)
        gid=ec.codes_grib_new_from_file(f)
        if gid is None:
            raise ValueError("No GRIB2 message")
        try:
            if ec.codes_get(gid,"gridType")!="regular_ll":
                raise ValueError("Expected regular latitude-longitude GRIB")
            actual = f"{ec.codes_get_long(gid,'dataDate'):08d}{ec.codes_get_long(gid,'dataTime')//100:02d}"
            if actual != stamp or ec.codes_get_long(gid,"endStep")!=hour:
                raise ValueError(f"Wrong run/step: {actual}, {ec.codes_get(gid,'endStep')}")
            if interval is not None:
                start,kind=interval
                if ec.codes_get_long(gid,'startStep')!=start or ec.codes_get(gid,'stepType')!=kind:
                    raise ValueError(f'Unexpected extrema interval at +{hour}: {ec.codes_get(gid,"stepRange")}')
            ni,nj=ec.codes_get_long(gid,"Ni"),ec.codes_get_long(gid,"Nj")
            vals=ec.codes_get_values(gid)
            lat=ec.codes_get_array(gid,"latitudes")
            lon=(ec.codes_get_array(gid,"longitudes")+180)%360-180
            if ec.codes_get_long(gid,"jPointsAreConsecutive"):
                vals,lat,lon=[a.reshape(ni,nj).T for a in (vals,lat,lon)]
            else:
                vals,lat,lon=[a.reshape(nj,ni) for a in (vals,lat,lon)]
            if ec.codes_get_long(gid,"alternativeRowScanning"):
                raise ValueError("Unsupported alternating scan layout")
            xx,yy=lon[0,:],lat[:,0]
            if not (np.allclose(lon,xx[None,:]) and np.allclose(lat,yy[:,None])):
                raise ValueError("Grid coordinate axes not rectangular")
            missing=ec.codes_get_double(gid,"missingValue")
            if x is None and y is None:
                # Preserve the actual published DWD grid, including its origin
                # and spacing; never regrid an already high-resolution field.
                ix,iy=np.argsort(xx),np.argsort(yy)
                out=vals[np.ix_(iy,ix)].astype(float)
                out[(out==missing)|(~np.isfinite(out))|(np.abs(out)>1e8)]=np.nan
                return xx[ix],yy[iy],out
            xi=np.abs(xx[None,:]-x[:,None]).argmin(axis=1)
            yi=np.abs(yy[None,:]-y[:,None]).argmin(axis=1)
            out=vals[np.ix_(yi,xi)].astype(float)
            out[(y<yy.min()-1e-5)|(y>yy.max()+1e-5),:]=np.nan
            out[:,(x<xx.min()-1e-5)|(x>xx.max()+1e-5)]=np.nan
            out[(out==missing)|(~np.isfinite(out))|(np.abs(out)>1e8)]=np.nan
            return out
        finally:
            ec.codes_release(gid)


def pack(values, scale):
    scaled=np.rint(values/scale)
    valid=np.isfinite(scaled)&(scaled>=-32767)&(scaled<=32767)
    encoded=np.where(valid,scaled,-32768).astype("<i2")
    return base64.b64encode(encoded.tobytes()).decode("ascii")


class RegionalFieldTransport:
    """One bounded four-worker session pool for regional native ICON-EU fields.

    One connection session per worker; no concurrent use of a Session. Source
    inventories, validation, decoded geometry, field coverage and output schema
    are unchanged. No adapter retries beyond the existing three attempts.
    """
    def __init__(self):
        import requests
        self.requests=requests
        self.local=threading.local()
        self.sessions=[]
        self.lock=threading.Lock()
        self.pool=concurrent.futures.ThreadPoolExecutor(max_workers=4)
    def __enter__(self):return self
    def __exit__(self,*args):
        try:self.pool.shutdown(wait=True)
        finally:
            for session in self.sessions:session.close()
    def get(self,url):
        if not hasattr(self.local,'session'):
            session=self.requests.Session()
            with self.lock:self.sessions.append(session)
            self.local.session=session
        session=self.local.session
        for attempt in range(3):
            try:
                # Match original compressed GRIB payload bytes, not a
                # transparent HTTP content-encoding transformation.
                with session.get(url,timeout=45,headers={'User-Agent':'WetterApp-Prototype/1.0','Accept-Encoding':'identity'}) as r:
                    if r.status_code!=200:
                        raise urllib.error.HTTPError(url,r.status_code,r.reason,r.headers,None)
                    return r.content
            except (self.requests.RequestException,urllib.error.HTTPError) as exc:
                delay=2*(attempt+1)
                if isinstance(exc,urllib.error.HTTPError):
                    if exc.code not in (408,429,500,502,503,504):raise
                    retry=exc.headers.get('Retry-After') if exc.headers else None
                    if retry:
                        try:
                            seconds=float(retry)
                        except ValueError:
                            try:seconds=(email.utils.parsedate_to_datetime(retry)-dt.datetime.now(dt.timezone.utc)).total_seconds()
                            except (ValueError,TypeError):raise exc
                        if not np.isfinite(seconds) or seconds>45:raise exc
                        delay=max(delay,seconds)
                if attempt==2:raise
                time.sleep(delay)

def model_data(model,selected=None,native=False,sink=None,core_hours=None):
    if model=='icon-eu' and native and MODELS[model]['bounds'][0]>0:
        with RegionalFieldTransport() as transport:
            return _model_data(model,selected,native,sink,core_hours,transport)
    return _model_data(model,selected,native,sink,core_hours)


def _model_data(model,selected=None,native=False,sink=None,core_hours=None,transport=None):
    cfg=MODELS[model]; hours=cfg["hours"]; x,y=target_grid(cfg)
    stamp,offers=selected or choose_run(model,hours)
    if native:
        x,y=native_axes(model,cfg)
    sampler=make_sampler(model,stamp,x,y)
    grid=dict(west=float(x[0]),south=float(y[0]),step=float(x[1]-x[0]) if native else cfg['delta'],nx=len(x),ny=len(y),scale=.1,missing=-32768)
    def read(url,hh,variable,interval=None,*,level=None):
        if transport:return sample_field(sampler,url,stamp,hh,variable,interval,level=level,downloader=transport.get)
        return sample_field(sampler,url,stamp,hh,variable,interval,level=level)
    def field_pool():
        return contextlib.nullcontext(transport.pool) if transport else concurrent.futures.ThreadPoolExecutor(max_workers=4)
    # More low-level pressure surfaces are essential for AGL wind/parcel
    # profiles. Keep the large legacy European snapshot within its size cap.
    detailed=native and (model=='icon-d2' or cfg['bounds'][0]>0)
    extras={**EXTRA,**({'ps':('ps',.01,0,.1)} if native else {})}
    pressure_specs={v:dict(levels) for v,levels in PRESSURE.items()}
    if detailed:
        for v,levels in pressure_specs.items():
            key,fac,offset=levels[850]
            levels.update({n:(key[:-3]+str(n),fac,offset) for n in (1000,975,950,900,800,600,400)})
    orog=None
    if native:
        try:
            url=listing(model,stamp,'hsurf').get((stamp,0))
            if url:orog=transport.pool.submit(read,url,0,'hsurf').result() if transport else read(url,0,'hsurf')
        except Exception as exc:print(f'Optional {model} model terrain: {exc}',flush=True)
    def optional_listing(v):
        try: return v,listing(model,stamp,v)
        except Exception as exc:
            print(f"Optional {model} {v}: {exc}",flush=True);return v,{}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        extra_offers=dict(pool.map(optional_listing,extras))
    def pressure_offer(v):
        try:return v,pressure_listing(model,stamp,v,pressure_specs[v])
        except Exception as exc:
            print(f"Optional pressure {model} {v}: {exc}",flush=True);return v,{}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        pressure_offers=dict(pool.map(pressure_offer,pressure_specs))
    print(f"{model}: {stamp} · {len(hours)} steps",flush=True)
    frames={}
    for hour in hours:
        core=core_hours is None or hour in core_hours
        def get(variable):
            if not core and (stamp,hour) not in offers[variable]:return variable,None
            return variable,read(offers[variable][stamp,hour],hour,variable)
        with field_pool() as pool:
            fields=dict(pool.map(get,VARIABLES))
        temp=fields["t_2m"]-273.15 if fields['t_2m'] is not None else None
        dew=fields["td_2m"]-273.15 if fields['td_2m'] is not None else None
        precip=fields["tot_prec"]
        wind=fields['u_10m'] is not None and fields['v_10m'] is not None
        # Preserve true cumulative values; interval amounts are differences.
        frames[str(hour)]={key:pack(value,scale) for key,value,scale in (
            ("temp2",temp,.1),("dew",dew,.1),("wind",np.hypot(fields["u_10m"],fields["v_10m"])*3.6 if wind else None,.1),
            ("slp",fields["pmsl"]/100 if fields['pmsl'] is not None else None,.1),("rainTotal",precip,.1),("cloud",fields["clct"],.1),
        ) if value is not None}
        # Meteorological direction (direction from which the wind blows).
        if wind:frames[str(hour)]["winddir"]=pack((np.degrees(np.arctan2(-fields["u_10m"],-fields["v_10m"]))+360)%360,.1)
        if orog is not None:frames[str(hour)]['orog']=pack(orog,1)
        def extra_field(variable):
            url=extra_offers[variable].get((stamp,hour))
            if not url:return None
            try:
                key,factor,offset,scale=extras[variable]
                if key in ('tmin','tmax') and hour==0:return None
                interval=((hour-1)//6*6,'min' if key=='tmin' else 'max') if key in ('tmin','tmax') else None
                values=read(url,hour,variable,interval)
                return key,pack(values*factor+offset,scale)
            except Exception as exc:
                print(f"Optional {model} {variable} +{hour}: {exc}",flush=True);return None
        with field_pool() as pool:
            for result in pool.map(extra_field,extras):
                if result:frames[str(hour)][result[0]]=result[1]
        def pressure_field(entry):
            variable,level,spec=entry
            url=pressure_offers[variable].get((stamp,hour,level))
            if not url:return None
            try:
                key,factor,offset=spec
                values=read(url,hour,variable,level=level)
                return key,values*factor+offset
            except Exception as exc:
                print(f"Optional pressure {model} {variable} {level} +{hour}: {exc}",flush=True);return None
        with field_pool() as pool:
            pressure=dict(r for r in pool.map(pressure_field,[(v,l,s) for v,levels in pressure_specs.items() for l,s in levels.items()]) if r)
        if 'u300' in pressure and 'v300' in pressure:
            pressure['jet']=np.hypot(pressure['u300'],pressure['v300'])
        for low,key in [(850,'lapse'),(700,'lapse7')]:
            if all(k in pressure for k in (f't{low}','t500',f'z{low}','z500')):
                thickness=(pressure['z500']-pressure[f'z{low}'])/100
                pressure[key]=np.divide(pressure[f't{low}']-pressure['t500'],thickness,out=np.full_like(thickness,np.nan),where=thickness>0)
        for key,value in pressure.items():
            frames[str(hour)][key]=pack(value,.1)
        if core and (temp is None or not np.isfinite(temp).any()):
            raise ValueError("Empty temperature field")
        if sink is not None:sink(grid,hour,frames.pop(str(hour)),{**{key:scale for key,_,_,scale in extras.values()},'orog':1})
        print(f"{model} +{hour:03d}h",flush=True)
    start=dt.datetime.strptime(stamp,"%Y%m%d%H").replace(tzinfo=dt.timezone.utc)
    return dict(schema=1,model=cfg["name"],source="Deutscher Wetterdienst (DWD) Open Data",sourceUrl=f"{ROOT}/{model}/",sourceGrid=sampler.metadata(),run=start.isoformat(),generated=dt.datetime.now(dt.timezone.utc).isoformat(),grid=grid,scales={key:scale for key,_,_,scale in EXTRA.values()},extremaWindowHours=6,hours=hours,frames=frames)


def main():
    parser=argparse.ArgumentParser();parser.add_argument("--output",default="data");parser.add_argument("--models",nargs="+",choices=MODELS,default=list(MODELS));args=parser.parse_args()
    output=Path(args.output);output.mkdir(parents=True,exist_ok=True)
    # Build all outputs first, so a failed model cannot replace only half.
    for model in args.models:
        path=output/f"{model}.json";temp=path.with_suffix(".tmp")
        selected=choose_run(model,MODELS[model]['hours'])
        if path.exists() and dt.datetime.fromisoformat(json.loads(path.read_text())['run']).strftime('%Y%m%d%H')>=selected[0]:
            print(f'{model}: newest run already published',flush=True);continue
        payload=model_data(model,selected)
        temp.write_text(json.dumps(payload,separators=(",",":")),encoding="utf8");os.replace(temp,path)


if __name__=="__main__":
    main()

