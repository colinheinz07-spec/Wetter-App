"""Build native hourly location forecasts directly from DWD GRIB2 Open Data.

Map verified native ICON cells to the existing point-tile grid.
The shared nearest-cell table preserves cumulative and categorical inputs.
"""
import argparse
import concurrent.futures as cf
import datetime as dt
import json
import runpy
from pathlib import Path
from zoneinfo import ZoneInfo
import numpy as np

HERE=Path(__file__).parent
API=runpy.run_path(str(HERE/'ingest-icon.py'))
freshness=runpy.run_path(str(Path(__file__).with_name('icon-freshness.py')))
POINT=runpy.run_path(str(HERE/'native-point.py'))
PointTiles=POINT['PointTiles']
CORE=API['VARIABLES']
# Optional DWD single-level fields; absent fields never substitute zero.
EXTRA={k:v for k,v in API['EXTRA'].items() if k in {
    'vmax_10m','h_snow','w_snow','rho_snow','snow_gsp','snow_con','vis','relhum_2m','clcl','clcm','clch','t_g','t_5cm',
    'ww','tmin_2m','tmax_2m','t_snow','snowlmt','hzerocl','cape_ml','cin_ml',
    'cape_mu','cin_mu','tqv','bas_con','top_con','htop_dc'}}
EXTRA['vis']=('visibility',.001,0,.01)  # 10 m precision for dense-fog thresholds
HOURLY={'vmax_10m','h_snow','vis','relhum_2m','clcl','t_g','t_5cm','ww','tmin_2m','tmax_2m'}

def optional_field_due(model, variable, hour):
    # The D2 source provides both cumulative solid-water components at every
    # native hourly lead. A three-hour sampling cadence made an otherwise
    # complete hourly precipitation interval impossible to partition.
    if not hour and variable in ('tmin_2m','tmax_2m'):
        return False
    return variable in HOURLY or (model == 'icon-d2' and variable in ('snow_gsp','snow_con')) or hour % 3 == 0


def build(model,stamp,offers,hours,output):
    run=dt.datetime.strptime(stamp,'%Y%m%d%H').replace(tzinfo=dt.timezone.utc).isoformat()
    gen=dt.datetime.now(dt.timezone.utc).isoformat()
    def listing(v):
        try: return v,API['listing'](model,stamp,v)
        except Exception as exc: print(f'{v}: {exc}',flush=True);return v,{}
    with cf.ThreadPoolExecutor(max_workers=5) as pool: extra=dict(pool.map(listing,EXTRA))
    xx,yy=API['native_axes'](model,API['MODELS'][model]);step=float(xx[1]-xx[0])
    sampler=API['make_sampler'](model,stamp,xx,yy)
    grid=dict(west=float(xx[0]),south=float(yy[0]),step=step,nx=len(xx),ny=len(yy),scale=.1,missing=-32768)
    writer=PointTiles(output,API['MODELS'][model]['name'],run,gen,hours,extrema=6,quick=True)
    writer.meta['sourceGrid']=sampler.metadata()
    if model=='icon-d2': writer.enable_native_interval_mass()
    previous=None; previous_hour=None
    scales={k:s for k,_,_,s in EXTRA.values()}
    def read(url,h,variable,interval=None):
        return API['sample_field'](sampler,url,stamp,h,variable,interval)
    with cf.ThreadPoolExecutor(max_workers=5) as pool:
        for h in hours:
            def core(v): return v,read(offers[v][stamp,h],h,v)
            values=dict(pool.map(core,CORE));t=values['t_2m']-273.15;u,v=values['u_10m'],values['v_10m']
            rain=values['tot_prec']
            arrays=dict(temp2=t,dew=values['td_2m']-273.15,wind=np.hypot(u,v)*3.6,
                        winddir=(np.degrees(np.arctan2(-u,-v))+360)%360,slp=values['pmsl']/100,cloud=values['clct'],rainTotal=rain)
            def optional(var):
                if not optional_field_due(model,var,h):return None
                url=extra[var].get((stamp,h))
                if not url:return None
                key,factor,offset,_=EXTRA[var]
                interval=((h-1)//6*6,'min' if var=='tmin_2m' else 'max') if var in ('tmin_2m','tmax_2m') else None
                try:return key,read(url,h,var,interval)*factor+offset
                except Exception as exc:print(f'{var} +{h}: {exc}',flush=True);return None
            arrays.update(r for r in pool.map(optional,EXTRA) if r)
            if 'rh2' not in arrays:
                td=arrays['dew'];arrays['rh2']=np.clip(100*np.exp(17.625*td/(243.04+td)-17.625*t/(243.04+t)),0,100)
            # Use only raw already decoded arrays from consecutive hourly
            # leads of this exact native run; no second source request.
            mass=None
            if model=='icon-d2':
                if previous_hour==h-1:mass=POINT['native_interval_mass'](previous,arrays)
                if mass is not None and not np.any(mass[0]):mass=None
                previous={k:arrays[k] for k in POINT['MASS_FIELDS'] if k in arrays};previous_hour=h
            writer.add(grid,h,{k:API['pack'](a,scales.get(k,.1)) for k,a in arrays.items()},scales,native_mass=mass)
            print(f'{model} {stamp} +{h:02d}: {len(arrays)} fields',flush=True)
    writer.finish()

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--model',choices=API['MODELS'],required=True)
    p.add_argument('--output',required=True)
    p.add_argument('--previous-manifest',type=Path)
    p.add_argument('--required-source-manifest',type=Path)
    p.add_argument('--max-steps',type=int,choices=range(2,50),metavar='2–49')
    args=p.parse_args()
    if args.max_steps and (args.previous_manifest or args.required_source_manifest):
        p.error('--max-steps is test-only and cannot be used with a publication manifest')
    previous=json.loads(args.previous_manifest.read_text()) if args.previous_manifest else None
    required=None
    if args.required_source_manifest:
        source=json.loads(args.required_source_manifest.read_text())
        required=freshness['pending_point_followup'](API,args.model,source,previous)
        if required is None:
            print(f'{args.model}: no new eligible hourly surface product for point follow-up',flush=True)
            return
    stamp,offers,hours=freshness['select_hourly_run'](API,args.model)
    if required:
        freshness['require_point_followup'](args.model,required,stamp,hours)
    status=freshness['forecast_publication_decision'](API,args.model,previous,stamp,hours)
    print(f'{args.model}: {stamp} +{hours[-1]} publication={status}',flush=True)
    if status!='publish':return
    if args.max_steps:hours=hours[:args.max_steps]
    build(args.model,stamp,offers,hours,args.output)
    if args.max_steps:return
    # An older cycle covering local midnight supplies the elapsed half of Today.
    run=dt.datetime.strptime(stamp,'%Y%m%d%H').replace(tzinfo=dt.timezone.utc)
    midnight=dt.datetime.now(dt.timezone.utc).astimezone(ZoneInfo('Europe/Berlin')).replace(hour=0,minute=0,second=0,microsecond=0).astimezone(dt.timezone.utc)
    if run>midnight:
        try:
            past,offers=API['choose_run'](args.model,list(range(49)),now=midnight)
            start=dt.datetime.strptime(past,'%Y%m%d%H').replace(tzinfo=dt.timezone.utc)
            last=min(48,int((run-start).total_seconds()/3600)+6)
            build(args.model,past,offers,list(range(last+1)),Path(args.output)/'anchor')
        except Exception as exc:print(f'Anchor unavailable: {exc}; latest forecast remains valid',flush=True)

if __name__=='__main__':main()
