"""DWD v1 inventories and conservative ICON remapping.

No field values are synthesized. All targets use one deterministic nearest
source cell per UUID, and cells outside the domain or with missing data remain
missing. Categorical and cumulative fields are not blended across cells.
"""
import bz2
from datetime import datetime, timedelta
from html.parser import HTMLParser
import re
import tempfile
from urllib.parse import quote, unquote

import numpy as np

ROOT = 'https://opendata.dwd.de/weather/nwp/v1/m'
STEP = re.compile(r'PT(\d{3})H00M\.grib2$')
SUPPORTED = {'icon-d2', 'icon-eu'}
# Chord-radius equivalent of the distances below. The support gate is about
# 1.5 times the nominal mesh spacing, not a meteorological interpolation.
RADIUS_KM = {'icon-d2': 3.5, 'icon-eu': 10.5}


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.names = []

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            self.names.extend(unquote(v) for k,v in attrs if k=='href' and v)


def inventory(download, model, variable, stamp, level=None):
    if model not in SUPPORTED or not re.fullmatch(r'[a-z0-9_]+',variable):
        raise ValueError('Unsupported DWD v1 product')
    cycle = datetime.strptime(stamp,'%Y%m%d%H').strftime('%Y-%m-%dT%H:00')
    levelpath = '' if level is None else f'/lvt1/100/lv1/{int(level)*100}'
    url=f'{ROOT}/{model}/p/{variable.upper()}{levelpath}/r/{quote(cycle,safe="")}/s/'
    parser=Links()
    parser.feed(download(url).decode('utf-8'))
    return {int(m[1]):url+name for name in parser.names if (m:=STEP.fullmatch(name))}


def xyz(lat, lon):
    phi,lam=np.radians(lat),np.radians(lon)
    cos=np.cos(phi)
    return np.column_stack((cos*np.cos(lam),cos*np.sin(lam),np.sin(phi)))


def decoded(blob, stamp, hour, interval=None, *, coordinate=None, wind=False, accumulated=False, level=None):
    import eccodes as ec
    with tempfile.TemporaryFile() as f:
        f.write(bz2.decompress(blob) if blob.startswith(b'BZh') else blob)
        f.seek(0)
        gid=ec.codes_grib_new_from_file(f)
        if gid is None:
            raise ValueError('No DWD v1 GRIB2 message')
        try:
            if ec.codes_get(gid,'gridType')!='unstructured_grid':
                raise ValueError('v1 source lacks its ICON unstructured grid')
            uid=ec.codes_get(gid,'uuidOfHGrid').lower()
            if not re.fullmatch(r'[0-9a-f]{32}',uid) or uid=='0'*32:
                raise ValueError('Invalid source horizontal-grid UUID')
            ref=datetime.strptime(stamp,'%Y%m%d%H')
            valid=ref+timedelta(hours=hour)
            for d,kind in ((ref,'data'),(valid,'validity')):
                if (ec.codes_get_long(gid,kind+'Date'),ec.codes_get_long(gid,kind+'Time')) != (int(d.strftime('%Y%m%d')),d.hour*100):
                    raise ValueError(f'Unexpected DWD reference/validity at +{hour} h')
            if interval is not None or accumulated:
                start,kind=(0,'accum') if accumulated else interval
                ec.codes_set(gid,'stepUnits','h')
                if (ec.codes_get_long(gid,'startStep'),ec.codes_get_long(gid,'endStep'),ec.codes_get(gid,'stepType'))!=(start,hour,kind):
                    raise ValueError(f'Unexpected DWD interval at +{hour} h')
                if accumulated and ec.codes_get(gid,'units') not in ('kg m**-2','kg m-2','mm'):
                    raise ValueError('DWD precipitation accumulation units differ')
            if level is not None and (ec.codes_get(gid,'typeOfLevel')!='isobaricInhPa' or ec.codes_get_long(gid,'level')!=level):
                raise ValueError(f'Unexpected DWD pressure level: expected {level} hPa')
            if wind and ec.codes_is_defined(gid,'uvRelativeToGrid') and ec.codes_get_long(gid,'uvRelativeToGrid'):
                raise ValueError('DWD v1 wind is grid-relative, no validated rotation')
            if coordinate and ec.codes_get(gid,'units').lower()!=('degree n' if coordinate=='clat' else 'degree e'):
                raise ValueError(f'Unexpected {coordinate} coordinate units')
            data=ec.codes_get_values(gid)
            if ec.codes_get_long(gid,'numberOfDataPoints')!=len(data):
                raise ValueError('DWD ICON data count mismatch')
            if ec.codes_get_long(gid,'bitmapPresent'):
                bitmap=ec.codes_get_array(gid,'bitmap')
                if len(bitmap)!=len(data):
                    raise ValueError('DWD ICON bitmap count mismatch')
                data[bitmap==0]=np.nan
            data[~np.isfinite(data)|(np.abs(data)>1e8)]=np.nan
            return uid,data
        finally:
            ec.codes_release(gid)


class Grid:
    """Immutable geometry for one DWD cycle and one rectangular output grid."""
    def __init__(self, download, model, stamp, x, y):
        from scipy.spatial import ConvexHull, cKDTree
        pair=[]
        for field in ('clat','clon'):
            url=inventory(download,model,field,stamp)[0]
            pair.append(decoded(download(url),stamp,0,coordinate=field))
        (uid,lat),(other,lon)=pair
        if uid!=other or lat.size!=lon.size or lat.size<4 or not np.isfinite(lat).all() or not np.isfinite(lon).all() or (np.abs(lat)>90).any() or (np.abs(lon)>180).any():
            raise ValueError('Inconsistent DWD CLAT/CLON source grids')
        self.uuid,self.count,self.shape=uid,lat.size,(len(y),len(x))
        self.radius=RADIUS_KM[model]
        s=xyz(lat,lon)
        tx,ty=np.meshgrid(x,y)
        t=xyz(ty.ravel(),tx.ravel())
        dist,self.idx=cKDTree(s).query(t,distance_upper_bound=2*np.sin(self.radius/(2*6371.0088)))
        self.mask=~np.isfinite(dist)
        # Hull in a local tangent (gnomonic) chart. Projection sends spherical
        # great-circle boundaries to straight segments; no edge extrapolation.
        center=s.mean(axis=0);center/=np.linalg.norm(center)
        east=np.cross([0,0,1],center);east/=np.linalg.norm(east)
        north=np.cross(center,east)
        def project(vec):
            return np.column_stack((vec@east,vec@north))/(vec@center)[:,None]
        hull=ConvexHull(project(s))
        q=project(t)
        for coeff in hull.equations:
            self.mask|=q[:,0]*coeff[0]+q[:,1]*coeff[1]+coeff[2]>1e-10
        self.idx=self.idx.astype(np.int32)
        self.idx[self.mask]=0
        self.idx.flags.writeable=self.mask.flags.writeable=False

    def metadata(self):
        return {'type':'unstructured_grid','uuid':self.uuid,'mapping':'nearest-cell-center','maxDistanceKm':self.radius}

    def sample(self, blob, stamp, hour, interval=None, *, wind=False, accumulated=False, level=None):
        uid,data=decoded(blob,stamp,hour,interval,wind=wind,accumulated=accumulated,level=level)
        if uid!=self.uuid or data.size!=self.count:
            raise ValueError('DWD ICON field differs from verified horizontal grid')
        out=data[self.idx]
        out[self.mask]=np.nan
        return out.reshape(self.shape)
