"""Independent measured radar reflectivity and licensed MTG GeoColour imagery."""
import base64
import datetime as dt
import hashlib
import io
import json
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as et
from pathlib import Path

import h5py
import numpy as np
from PIL import Image
from pyproj import CRS, Transformer

NOW=dt.datetime.now(dt.timezone.utc)
DWD='https://opendata.dwd.de/weather/radar/composite/dmax/'
SAT='https://view.eumetsat.int/geoserver/mtg_fd/wms'
SAT_LAYER='mtg_fd:rgb_geocolour'  # EO:EUM:DAT:0913, CC BY 4.0
DBZ=[5,15,25,35,45,50,55,60]
COLORS=['#9acbff','#377ce5','#3bbc68','#d2e838','#f9a52b','#ed412e','#b70082','#6400aa']

def get(url):
    with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'WetterApp/1.0'}),timeout=45) as response:return response.read()

def timestamp(s):
    return dt.datetime.fromisoformat(s.replace('Z','+00:00'))

def text(v):return v.decode() if isinstance(v,bytes) else str(v)

def image_record(image, time, bounds, source):
    return dict(time=time.isoformat(),bounds=bounds,png=base64.b64encode(image).decode('ascii'),source=source)

def reflectivity(previous_time=None):
    names=re.findall(r'href="(composite_dmax_(\d{8})_(\d{4})-hd5)"',get(DWD).decode())
    offers=sorted([(dt.datetime.strptime(date+hour,'%Y%m%d%H%M').replace(tzinfo=dt.timezone.utc),name) for name,date,hour in names],reverse=True)
    recent=[(time,name) for time,name in offers[:3] if NOW-dt.timedelta(minutes=60)<=time<=NOW]
    if not recent:return 'source_no_recent',None
    newer=[(time,name) for time,name in recent if previous_time is None or time>previous_time]
    if not newer:return 'no_newer',None
    for time,name in newer:
        try:
            with h5py.File(io.BytesIO(get(DWD+name)),'r') as h:
                what=h['what'].attrs
                actual=dt.datetime.strptime(text(what['date'])+text(what['time']),'%Y%m%d%H%M%S').replace(tzinfo=dt.timezone.utc)
                if actual!=time:raise ValueError('Radar filename and ODIM observation time disagree')
                where=h['where'].attrs;projection=CRS.from_user_input(text(where['projdef']));tr=Transformer.from_crs('EPSG:4326',projection,always_xy=True)
                data_group=None
                for ds in (h[k] for k in h if k.startswith('dataset')):
                    for g in (ds[k] for k in ds if k.startswith('data')):
                        w=g['what'].attrs
                        if text(w['quantity']).upper() in ('DBZH','DBZ','DBZV','DBZHC','DBZH_MAX'):data_group=g;break
                    if data_group is not None:break
                if data_group is None:raise ValueError('No reflectivity quantity found')
                w=data_group['what'].attrs;raw=data_group['data'][:];ny,nx=raw.shape
                if (nx,ny)!=(int(where['xsize']),int(where['ysize'])):raise ValueError('Unexpected radar shape')
                x0,y0=tr.transform(float(where['LL_lon']),float(where['LL_lat']))
                xs,ys=float(where['xscale']),float(where['yscale'])
                if not all(np.isfinite(v) for v in (x0,y0,xs,ys)) or xs<=0 or ys<=0:raise ValueError('Invalid radar georeferencing')
                bounds=[2.,45.,18.,57.];width,height=800,600
                xx,yy=np.meshgrid(bounds[0]+(np.arange(width)+.5)/width*(bounds[2]-bounds[0]),bounds[3]-(np.arange(height)+.5)/height*(bounds[3]-bounds[1]))
                px,py=tr.transform(xx,yy);ix=np.floor((px-x0)/xs).astype(int);iy=ny-1-np.floor((py-y0)/ys).astype(int)
                inside=(ix>=0)&(ix<nx)&(iy>=0)&(iy<ny);v=raw[np.clip(iy,0,ny-1),np.clip(ix,0,nx-1)]
                nodata,undetect=w['nodata'],w['undetect']
                if nodata==undetect:raise ValueError('Ambiguous radar missing/undetect markers')
                gain,offset=float(w['gain']),float(w['offset'])
                if not np.isfinite(gain) or gain<=0 or not np.isfinite(offset):raise ValueError('Invalid reflectivity calibration')
                dbz=v.astype(float)*gain+offset
                observed=inside&(v!=nodata)&np.isfinite(v)
                valid=observed&(v!=undetect)&np.isfinite(dbz)
                # Explicit undetect is observed coverage below detection, not a missing pixel.
                if not np.any(valid|(observed&(v==undetect))):raise ValueError('No valid measured or undetect radar coverage')
                rgba=np.zeros((height,width,4),dtype=np.uint8)
                for i,lower in enumerate(DBZ):
                    mask=valid&(dbz>=lower);color=bytes.fromhex(COLORS[i][1:]);rgba[mask]=[color[0],color[1],color[2],235]
                buf=io.BytesIO();Image.fromarray(rgba,'RGBA').save(buf,format='PNG',optimize=True)
                print(f'DMAX {time.isoformat()} {nx}x{ny} dBZ',flush=True)
                return 'new',image_record(buf.getvalue(),time,bounds,'DWD DMAX · maximale Radarreflektivität')
        except Exception as e:print(f'DMAX {name}: {e}',flush=True)
    return 'source_error',None

def satellite(previous_time=None):
    layer=None;service=SAT;xml=None
    # Work on advertised metadata, never assume the current clock is image time.
    for endpoint in [SAT,'https://view.eumetsat.int/geoserver/wms']:
        try:
            xml=et.fromstring(get(endpoint+'?service=WMS&request=GetCapabilities&version=1.3.0'))
            for elem in xml.iter():elem.tag=elem.tag.split('}')[-1]
            layer=next((l for l in xml.iter('Layer') if (l.findtext('Name') or '').split(':')[-1]==SAT_LAYER.split(':')[-1] and (endpoint==SAT or (l.findtext('Name') or '').startswith('mtg_fd:'))),None)
            if layer is not None:service=endpoint;break
        except Exception as exc:print('GeoColour capabilities:',endpoint,exc,flush=True)
    if layer is None:
        print('Advertised GeoColour candidates:',[(l.findtext('Name'),l.findtext('Title')) for l in (xml.iter('Layer') if xml is not None else []) if 'geocolour' in ((l.findtext('Name') or '')+(l.findtext('Title') or '')).lower()][:10],flush=True)
        raise ValueError('Licensed GeoColour product not advertised')
    dim=next((d for d in layer.findall('Dimension') if d.get('name','').lower()=='time'),None)
    if dim is None:raise ValueError('No satellite time dimension')
    times=[]
    for token in re.findall(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z',(dim.text or '')+' '+dim.get('default','')):
        t=timestamp(token)
        if NOW-dt.timedelta(hours=3)<=t<=NOW:times.append(t)
    if not times:return 'source_no_recent',None
    time=max(times)
    if previous_time is not None and time<=previous_time:return 'no_newer',None
    bounds=[-25.,34.,42.,71.];params=dict(service='WMS',version='1.1.1',request='GetMap',layers=layer.findtext('Name'),styles='',srs='EPSG:4326',bbox=','.join(map(str,bounds)),width=1000,height=600,format='image/png',transparent='true',time=time.strftime('%Y-%m-%dT%H:%M:%SZ'))
    image=get(service+'?'+urllib.parse.urlencode(params))
    if not image.startswith(b'\x89PNG\r\n\x1a\n'):raise ValueError('Satellite WMS returned no PNG')
    with Image.open(io.BytesIO(image)) as im:
        if im.size!=(1000,600):raise ValueError('Wrong satellite image size')
        im.verify()
    print('MTG GeoColour',time.isoformat(),flush=True)
    return 'new',image_record(image,time,bounds,'© EUMETSAT / NASA · MTG GeoColour · CC BY 4.0')

def record_time(item):
    try:
        time=timestamp(item['time'])
        if time.tzinfo is None or time>NOW:return None
        return time
    except (AttributeError,TypeError,KeyError,ValueError):return None

def verified_record_time(key,item):
    # Do not let a valid timestamp on a corrupt image block a same-time recovery.
    time=record_time(item)
    if time is None:return None
    bounds,size={'reflectivity':([2.,45.,18.,57.],(800,600)),
                 'satellite':([-25.,34.,42.,71.],(1000,600))}[key]
    try:
        if item['bounds']!=bounds or not isinstance(item['source'],str) or not item['source'].strip():return None
        encoded=item['png']
        if not isinstance(encoded,str) or not 1<=len(encoded)<=6_000_000:return None
        raw=base64.b64decode(encoded,validate=True)
        with Image.open(io.BytesIO(raw)) as im:
            if im.format!='PNG' or im.size!=size:return None
            im.verify()
        return time
    except (AttributeError,TypeError,KeyError,ValueError,OSError,Image.DecompressionBombError):return None

def main():
    out=Path('data/live-imagery.json');previous=json.loads(out.read_text()) if out.exists() else {}
    products={}
    fresh=0
    for key,fetch,max_age in [('reflectivity',reflectivity,60),('satellite',satellite,180)]:
        old=previous.get('products',{}).get(key)
        old_time=verified_record_time(key,old)
        state='source_error'
        try:
            state,item=fetch(old_time)
            if state=='new':
                new_time=verified_record_time(key,item)
                if new_time is None or (old_time is not None and new_time<=old_time):
                    raise ValueError('Non-monotonic imagery result')
                products[key]=item
        except Exception as exc:
            state='source_error';print(f'{key}: {exc}',flush=True)
        if key not in products and old_time is not None:
            # Preserve the last actual observation; consumer freshness policy still applies.
            products[key]=old
        published_time=verified_record_time(key,products.get(key))
        is_fresh=published_time is not None and NOW-published_time<dt.timedelta(minutes=max_age)
        fresh+=is_fresh
        print(json.dumps(dict(product=key,sourceStatus=state,
            previousTime=old_time.isoformat() if old_time else None,
            selectedTime=published_time.isoformat() if published_time else None,
            fresh=is_fresh,displayFresh=(published_time is not None and NOW-published_time<dt.timedelta(minutes=60 if key=='reflectivity' else 45)),
            newCandidate=state=='new' and products.get(key) is not old)),flush=True)
    if not fresh:raise RuntimeError('No fresh verified imagery available; last observations retained')
    payload=dict(schema=1,products=products)
    if payload!=previous:
        temporary=out.with_suffix('.tmp');temporary.write_text(json.dumps(payload,separators=(',',':')));temporary.replace(out)
        print('Local validated imagery snapshot updated; Git publication pending',flush=True)
    else:
        print('No imagery publication change',flush=True)
    # Compact metadata is linked to the exact published file, not the clock.
    # Only the existing imagery producer creates it, in the same Git commit.
    meta=Path('data/live-imagery.meta.json')
    info={}
    for key,item in products.items():
        raw=base64.b64decode(item['png'],validate=True)
        info[key]=dict(time=item['time'],pngSha256=hashlib.sha256(raw).hexdigest(),pngBytes=len(raw))
    encoded=json.dumps(dict(schema=1,payloadSha256=hashlib.sha256(out.read_bytes()).hexdigest(),products=info),separators=(',',':'))
    if not meta.exists() or meta.read_text()!=encoded:
        temporary=meta.with_suffix('.tmp');temporary.write_text(encoded);temporary.replace(meta)
        print('Local compact imagery metadata updated; Git publication pending',flush=True)

if __name__=='__main__':main()
