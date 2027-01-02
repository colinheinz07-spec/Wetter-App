"""Bounded ECMWF Open Data transport: validate exact ranges and retry transient failures."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import http.client
import json
import math
import re
import threading
from pathlib import Path
import runpy
import time
import urllib.error
import urllib.request


def retry_delay(headers, fallback, now):
    value=headers.get('Retry-After','') if headers else ''
    if not value:
        return fallback
    try:
        delay=int(value) if value.isdigit() else (parsedate_to_datetime(value)-now()).total_seconds()
    except (ValueError,TypeError,OverflowError):
        return fallback
    return max(fallback,delay)


def get(url, offset=None, length=None, *, open_url=urllib.request.urlopen, wait=time.sleep,
        now=lambda:datetime.now(timezone.utc)):
    if (offset is None)!=(length is None) or offset is not None and (offset<0 or length<=0):
        raise ValueError('Invalid GRIB byte range')
    headers={'User-Agent':'WetterApp/1.0'}
    if offset is not None:
        headers['Range']=f'bytes={offset}-{offset+length-1}'
    for attempt in range(3):
        delay=(1,3,0)[attempt]
        try:
            with open_url(urllib.request.Request(url,headers=headers),timeout=90) as res:
                if offset is not None and res.status!=206:
                    raise ValueError('Expected HTTP partial content')
                if offset is not None and not (res.headers.get('Content-Range') or '').startswith(
                    f'bytes {offset}-{offset+length-1}/'
                ):
                    raise ValueError('Unexpected HTTP byte range')
                data=res.read()
            if length is not None and len(data)!=length:
                raise http.client.IncompleteRead(data,max(0,length-len(data)))
            return data
        except urllib.error.HTTPError as error:
            if error.code not in (408,429,500,502,503,504) or attempt==2:
                raise
            delay=retry_delay(error.headers,delay,now)
            if delay>30:
                raise  # do not retry sooner than an explicit long rate-limit window
        except (OSError,http.client.IncompleteRead):
            if attempt==2:
                raise
        wait(delay)


def combined_ifs_index(fetch, base, *, now=lambda:datetime.now(timezone.utc)):
    """Select a complete combined IFS index from one official origin.
    Range offsets must never be reused at another origin. Replication lag (404)
    and exhausted transient transport may use the official mirrors, not explicit
    rate/access limits. All source and publication validation gates remain.
    """
    primary='https://data.ecmwf.int/forecasts/'
    if not base.startswith(primary) or '/ifs/0p25/' not in base:
        raise ValueError('Unexpected combined IFS source')
    suffix=base[len(primary):]
    origins=(base, 'https://storage.googleapis.com/ecmwf-open-data/'+suffix,
             'https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com/'+suffix)
    unavailable=[]; missing=[]
    for position, origin in enumerate(origins):
        try:
            body=fetch(origin+'.index')
            rows=[{**json.loads(line),'_base':origin} for line in body.splitlines() if line.strip()]
            if position:print(f'IFS combined index recovered via {origin}.index',flush=True)
            return rows
        except urllib.error.HTTPError as error:
            if (error.headers and error.headers.get('Retry-After')) or error.code not in (404,408,500,502,503,504):
                raise
            (missing if error.code==404 else unavailable).append(error)
        except (OSError,http.client.IncompleteRead) as error:
            unavailable.append(error)
    # Mixed transport errors and 404 are not proof that the run is absent.
    if unavailable:raise unavailable[-1]
    raise missing[-1]


# Independently checked 0.25-degree IFS core fields use narrowly bounded
# alternate-origin recovery. Other fields and normal transport are unchanged.
MAX_TEMP2_ALTERNATES=4
MAX_INDEX_BYTES=128000
MAX_TEMP2_BYTES=2*1024*1024
MAX_NATIVE_V10_BYTES=8*1024*1024
IFS_ORIGINS=('https://data.ecmwf.int/forecasts/',
             'https://storage.googleapis.com/ecmwf-open-data/',
             'https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com/')


class NoMirrorRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def transient_range_failure(error):
    # HTTP errors, explicit provider responses and decoder/identity errors are
    # never permission to try a different provider.
    if isinstance(error, urllib.error.HTTPError):
        return False
    if isinstance(error, urllib.error.URLError):
        error=error.reason
    return isinstance(error,(http.client.RemoteDisconnected,http.client.IncompleteRead,
                             ConnectionResetError,ConnectionAbortedError,
                             BrokenPipeError,TimeoutError))


def get_mirror_once(url, offset=None, length=None, *,
                    open_url=urllib.request.build_opener(NoMirrorRedirect()).open, expected_total=None,
                    max_bytes=MAX_TEMP2_BYTES):
    # One physical request; no redirects, retries or unbounded reads.
    if type(max_bytes) is not int or not 0<max_bytes<=MAX_NATIVE_V10_BYTES or (offset is None)!=(length is None) or offset is not None and (
        type(offset) is not int or type(length) is not int or offset<0 or not 0<length<=max_bytes
    ):
        raise ValueError('Invalid alternate temperature range')
    headers={'User-Agent':'WetterApp/1.0','Accept-Encoding':'identity'}
    limit=MAX_INDEX_BYTES if length is None else length
    if offset is not None:headers['Range']=f'bytes={offset}-{offset+length-1}'
    with open_url(urllib.request.Request(url,headers=headers),timeout=15) as res:
        if offset is None:
            if res.status!=200:raise ValueError('Unexpected alternate index HTTP status')
        else:
            match=re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)',res.headers.get('Content-Range') or '')
            if res.status!=206 or not match or tuple(map(int,match.groups()[:2]))!=(offset,offset+length-1) or int(match[3])<=offset+length-1:
                raise ValueError('Unexpected alternate HTTP byte range')
            if expected_total is not None and int(match[3])!=expected_total:
                raise ValueError('Alternate GRIB size differs from complete index')
        data=res.read(limit+1)
    if len(data)>limit or length is not None and len(data)!=length:
        raise ValueError('Invalid alternate body size')
    return data


def temperature_index_entry(rows, run, hour):
    candidates=[r for r in rows if isinstance(r,dict) and r.get('param')=='2t']
    if len(candidates)!=1:raise ValueError('Missing or duplicate alternate temperature field')
    r=candidates[0]
    expected=dict(date=run.strftime('%Y%m%d'),time=run.strftime('%H%M'),
                  type='fc',stream='oper',step=str(hour),levtype='sfc',param='2t')
    if any(r.get(k)!=v for k,v in expected.items()) or r.get('levelist') not in (None,''):
        raise ValueError('Wrong alternate temperature index identity')
    start,length=r.get('_offset'),r.get('_length')
    if type(start) is not int or type(length) is not int or start<0 or not 0<length<=MAX_TEMP2_BYTES:
        raise ValueError('Invalid alternate index range')
    for other in rows:
        if other is r:continue
        if not isinstance(other,dict):raise ValueError('Malformed alternate index row')
        o,n=other.get('_offset'),other.get('_length')
        if type(o) is not int or type(n) is not int or o<0 or n<=0:
            raise ValueError('Malformed alternate index range')
        if o<start+length and start<o+n:raise ValueError('Overlapping alternate index ranges')
    return r


def validate_temperature_grib(blob, run, hour, ec):
    if len(blob)<20 or blob[:4]!=b'GRIB' or blob[7]!=2 or int.from_bytes(blob[8:16],'big')!=len(blob) or blob[-4:]!=b'7777':
        raise ValueError('Invalid alternate GRIB framing')
    gid=ec.codes_new_from_message(blob)
    if gid is None:raise ValueError('Missing alternate GRIB message')
    try:
        labels={'shortName':'2t','typeOfLevel':'heightAboveGround','units':'K',
                'gridType':'regular_ll'}
        numbers={'paramId':167,'level':2,'dataDate':int(run.strftime('%Y%m%d')),
                 'dataTime':int(run.strftime('%H%M')),'startStep':hour,'endStep':hour}
        if any(ec.codes_get(gid,k)!=v for k,v in labels.items()) or any(ec.codes_get_long(gid,k)!=v for k,v in numbers.items()):
            raise ValueError('Wrong alternate temperature GRIB identity')
        for k in ('iDirectionIncrementInDegrees','jDirectionIncrementInDegrees'):
            if not math.isclose(ec.codes_get_double(gid,k),.25,rel_tol=0,abs_tol=1e-6):
                raise ValueError('Wrong alternate temperature grid resolution')
    finally:
        ec.codes_release(gid)


CORE_RANGE_FIELDS={
    ('u10',1,0):('10u',165,'heightAboveGround',10,'m s**-1'),
    ('v10',1,0):('10v',166,'heightAboveGround',10,'m s**-1'),
    ('slp',.01,0):('msl',151,'meanSea',0,'Pa'),
}


def wind_index_entry(rows,run,hour,*,full=False,param='10u',max_bytes=MAX_TEMP2_BYTES):
    if param not in {field[0] for field in CORE_RANGE_FIELDS.values()}:
        raise ValueError('Unsupported IFS core field')
    candidates=[r for r in rows if isinstance(r,dict) and r.get('param')==param]
    if len(candidates)!=1:raise ValueError('Missing or duplicate alternate core field')
    r=candidates[0]
    expected=dict(domain='g',date=run.strftime('%Y%m%d'),time=run.strftime('%H%M'),
                  expver='0001',type='fc',stream='oper',step=str(hour),levtype='sfc',param=param)
    expected['class']='od'
    if any(r.get(k)!=v for k,v in expected.items()) or r.get('levelist') not in (None,''):
        raise ValueError('Wrong alternate core field index identity')
    start,length=r.get('_offset'),r.get('_length')
    if type(start) is not int or type(length) is not int or start<0 or not 0<length<=max_bytes:
        raise ValueError('Invalid alternate core field index range')
    if full:
        offsets=[]
        for other in rows:
            if not isinstance(other,dict):raise ValueError('Malformed alternate core field index row')
            o,n=other.get('_offset'),other.get('_length')
            if type(o) is not int or type(n) is not int or o<0 or n<=0:raise ValueError('Malformed alternate core field index range')
            offsets.append((o,n))
        offsets.sort()
        if offsets[0][0]!=0 or any(o+n!=next_o for (o,n),(next_o,_) in zip(offsets,offsets[1:])):
            raise ValueError('Noncontiguous alternate core field index')
    return r


def validate_wind_grib(blob,run,hour,ec,*,spec=('u10',1,0),step=.25):
    if len(blob)<20 or blob[:4]!=b'GRIB' or blob[7]!=2 or int.from_bytes(blob[8:16],'big')!=len(blob) or blob[-4:]!=b'7777':
        raise ValueError('Invalid alternate core field GRIB framing')
    gid=ec.codes_new_from_message(blob)
    if gid is None:raise ValueError('Missing alternate core field GRIB message')
    try:
        param,pid,level_type,level,units=CORE_RANGE_FIELDS[spec]
        labels={'shortName':param,'typeOfLevel':level_type,'units':units,'gridType':'regular_ll'}
        numbers={'paramId':pid,'level':level,'dataDate':int(run.strftime('%Y%m%d')),
                 'dataTime':int(run.strftime('%H%M')),'startStep':hour,'endStep':hour}
        if step==.1:numbers.update(Ni=3600,Nj=1801)
        elif spec!=('u10',1,0):numbers.update(Ni=1440,Nj=721)
        if any(ec.codes_get(gid,k)!=v for k,v in labels.items()) or any(ec.codes_get_long(gid,k)!=v for k,v in numbers.items()):
            raise ValueError('Wrong alternate core field GRIB identity')
        for k in ('iDirectionIncrementInDegrees','jDirectionIncrementInDegrees'):
            if not math.isclose(ec.codes_get_double(gid,k),step,rel_tol=0,abs_tol=1e-6):
                raise ValueError('Wrong alternate core field grid resolution')
    finally:
        ec.codes_release(gid)


def cloud_index_entry(rows,run,hour,*,full=False):
    candidates=[r for r in rows if isinstance(r,dict) and r.get('param')=='tcc']
    if len(candidates)!=1:raise ValueError('Missing or duplicate alternate cloud field')
    r=candidates[0]
    expected=dict(domain='g',date=run.strftime('%Y%m%d'),time=run.strftime('%H%M'),
                  expver='0001',type='fc',stream='oper',step=str(hour),levtype='sfc',param='tcc')
    expected['class']='od'
    if any(r.get(k)!=v for k,v in expected.items()) or r.get('levelist') not in (None,''):
        raise ValueError('Wrong alternate cloud index identity')
    start,length=r.get('_offset'),r.get('_length')
    if type(start) is not int or type(length) is not int or start<0 or not 0<length<=MAX_TEMP2_BYTES:
        raise ValueError('Invalid alternate cloud index range')
    if full:
        offsets=[]
        for other in rows:
            if not isinstance(other,dict):raise ValueError('Malformed alternate cloud index row')
            o,n=other.get('_offset'),other.get('_length')
            if type(o) is not int or type(n) is not int or o<0 or n<=0:raise ValueError('Malformed alternate cloud index range')
            offsets.append((o,n))
        offsets.sort()
        if offsets[0][0]!=0 or any(o+n!=next_o for (o,n),(next_o,_) in zip(offsets,offsets[1:])):
            raise ValueError('Noncontiguous alternate cloud index')
    return r


def validate_cloud_grib(blob,run,hour,ec):
    if len(blob)<20 or blob[:4]!=b'GRIB' or blob[7]!=2 or int.from_bytes(blob[8:16],'big')!=len(blob) or blob[-4:]!=b'7777':
        raise ValueError('Invalid alternate cloud GRIB framing')
    gid=ec.codes_new_from_message(blob)
    if gid is None:raise ValueError('Missing alternate cloud GRIB message')
    try:
        labels={'shortName':'tcc','typeOfLevel':'entireAtmosphere','units':'(0 - 1)','gridType':'regular_ll'}
        numbers={'paramId':164,'level':0,'dataDate':int(run.strftime('%Y%m%d')),
                 'dataTime':int(run.strftime('%H%M')),'startStep':hour,'endStep':hour}
        if any(ec.codes_get(gid,k)!=v for k,v in labels.items()) or any(ec.codes_get_long(gid,k)!=v for k,v in numbers.items()):
            raise ValueError('Wrong alternate cloud GRIB identity')
        for k in ('iDirectionIncrementInDegrees','jDirectionIncrementInDegrees'):
            if not math.isclose(ec.codes_get_double(gid,k),.25,rel_tol=0,abs_tol=1e-6):
                raise ValueError('Wrong alternate cloud grid resolution')
    finally:
        ec.codes_release(gid)


# Independently recovered actual IFS-short 06Z +6 h dew point and snow
# water ranges after exhausted transport (2026-12-31). A different provider
# may only supply the same immutable field, not a different run or grid.
SHORT_WATER_FIELDS = {
    'dew': ('2d', 168, 'heightAboveGround', 2, 'K'),
    'snowWater': ('sd', 141, 'surface', 0, 'm of water equivalent'),
}


def short_water_index_entry(rows, run, hour, key, *, full=False):
    param, *_ = SHORT_WATER_FIELDS[key]
    candidates = [r for r in rows if isinstance(r, dict) and r.get('param') == param]
    if len(candidates) != 1:
        raise ValueError('Missing or duplicate alternate IFS-short field')
    r = candidates[0]
    expected = dict(domain='g', date=run.strftime('%Y%m%d'), time=run.strftime('%H%M'),
                    expver='0001', type='fc', stream='oper', step=str(hour), levtype='sfc', param=param)
    expected['class'] = 'od'
    if any(r.get(k) != v for k,v in expected.items()) or r.get('levelist') not in (None,''):
        raise ValueError('Wrong alternate IFS-short index identity')
    start,length = r.get('_offset'),r.get('_length')
    if type(start) is not int or type(length) is not int or start < 0 or not 0 < length <= MAX_TEMP2_BYTES:
        raise ValueError('Invalid alternate IFS-short index range')
    if full:
        offsets = []
        for other in rows:
            if not isinstance(other,dict): raise ValueError('Malformed alternate IFS-short index row')
            o,n = other.get('_offset'),other.get('_length')
            if type(o) is not int or type(n) is not int or o < 0 or n <= 0:
                raise ValueError('Malformed alternate IFS-short index range')
            offsets.append((o,n))
        offsets.sort()
        if offsets[0][0] != 0 or any(o+n != next_o for (o,n),(next_o,_) in zip(offsets,offsets[1:])):
            raise ValueError('Noncontiguous alternate IFS-short index')
    return r


def validate_short_water_grib(blob, run, hour, ec, key):
    param, pid, level_type, level, units = SHORT_WATER_FIELDS[key]
    if len(blob)<20 or blob[:4]!=b'GRIB' or blob[7]!=2 or int.from_bytes(blob[8:16],'big')!=len(blob) or blob[-4:]!=b'7777':
        raise ValueError('Invalid alternate IFS-short GRIB framing')
    gid=ec.codes_new_from_message(blob)
    if gid is None: raise ValueError('Missing alternate IFS-short GRIB')
    try:
        labels=dict(shortName=param,typeOfLevel=level_type,units=units,gridType='regular_ll')
        numbers=dict(paramId=pid,level=level,dataDate=int(run.strftime('%Y%m%d')),
                     dataTime=int(run.strftime('%H%M')),startStep=hour,endStep=hour,Ni=1440,Nj=721)
        if any(ec.codes_get(gid,k)!=v for k,v in labels.items()) or any(ec.codes_get_long(gid,k)!=v for k,v in numbers.items()):
            raise ValueError('Wrong alternate IFS-short GRIB identity')
        for k in ('iDirectionIncrementInDegrees','jDirectionIncrementInDegrees'):
            if not math.isclose(ec.codes_get_double(gid,k),.25,rel_tol=0,abs_tol=1e-6):
                raise ValueError('Wrong alternate IFS-short grid resolution')
    finally:
        ec.codes_release(gid)


# Main-cycle fields with independently verified 2027-01-02 00Z range
# failures. Recover only the same immutable field on the same 0.25° grid.
MAIN_025_FIELDS = {
    ('dew',1,-273.15): ('2d',168,'heightAboveGround',2,'K','instant'),
    ('cloud',100,0): ('tcc',164,'entireAtmosphere',0,'(0 - 1)','instant'),
    ('rainTotal',1000,0): ('tp',228,'surface',0,'m','accum'),
}


def main_025_index_entry(rows,run,hour,spec,*,full=False):
    param,*_=MAIN_025_FIELDS[spec]
    candidates=[r for r in rows if isinstance(r,dict) and r.get('param')==param]
    if len(candidates)!=1:raise ValueError('Missing or duplicate main IFS field')
    r=candidates[0]
    expected=dict(domain='g',date=run.strftime('%Y%m%d'),time=run.strftime('%H%M'),
                  expver='0001',type='fc',stream='oper',step=str(hour),levtype='sfc',param=param)
    expected['class']='od'
    if any(r.get(k)!=v for k,v in expected.items()) or r.get('levelist') not in (None,''):
        raise ValueError('Wrong main IFS index identity')
    start,length=r.get('_offset'),r.get('_length')
    if type(start) is not int or type(length) is not int or start<0 or not 0<length<=MAX_TEMP2_BYTES:
        raise ValueError('Invalid main IFS index range')
    if full:
        offsets=[]
        for other in rows:
            if not isinstance(other,dict):raise ValueError('Malformed main IFS index row')
            o,n=other.get('_offset'),other.get('_length')
            if type(o) is not int or type(n) is not int or o<0 or n<=0:
                raise ValueError('Malformed main IFS index range')
            offsets.append((o,n))
        offsets.sort()
        if offsets[0][0]!=0 or any(o+n!=next_o for (o,n),(next_o,_) in zip(offsets,offsets[1:])):
            raise ValueError('Noncontiguous main IFS index')
    return r


def validate_main_025_grib(blob,run,hour,ec,spec):
    param,pid,lt,level,units,step_type=MAIN_025_FIELDS[spec]
    if len(blob)<20 or blob[:4]!=b'GRIB' or blob[7]!=2 or int.from_bytes(blob[8:16],'big')!=len(blob) or blob[-4:]!=b'7777':
        raise ValueError('Invalid main IFS GRIB framing')
    gid=ec.codes_new_from_message(blob)
    if gid is None:raise ValueError('Missing main IFS GRIB')
    try:
        labels=dict(shortName=param,typeOfLevel=lt,units=units,gridType='regular_ll',stepType=step_type)
        numbers=dict(paramId=pid,level=level,dataDate=int(run.strftime('%Y%m%d')),
                     dataTime=int(run.strftime('%H%M')),startStep=0 if step_type=='accum' else hour,
                     endStep=hour,Ni=1440,Nj=721,numberOfDataPoints=1038240)
        if any(ec.codes_get(gid,k)!=v for k,v in labels.items()) or any(ec.codes_get_long(gid,k)!=v for k,v in numbers.items()):
            raise ValueError('Wrong main IFS GRIB identity')
        for k in ('iDirectionIncrementInDegrees','jDirectionIncrementInDegrees'):
            if not math.isclose(ec.codes_get_double(gid,k),.25,rel_tol=0,abs_tol=1e-6):
                raise ValueError('Wrong main IFS grid resolution')
    finally:
        ec.codes_release(gid)


class TemperatureRangeRecovery:
    def __init__(self, fetch=get_mirror_once):
        self.fetch=fetch
        self.lock=threading.Lock()
        self.attempts=0
        self.wind_attempts=0 # preserve one exact u10 recovery per importer
        self.core_attempts=set() # one recovery each for proven v10/MSL fields
        self.cloud_attempts=0 # at most two actual total-cloud range recoveries per compact IFS importer
        self.blocked=False
        self.main_025_attempts=set() # one recovery per proven main core field
        self.short_water_attempts=set() # one recovery per proven field, per process
        self.native_v10_attempted=False # at most one independently indexed .1-degree v10 recovery per importer

    def sample(self, ordinary, row, spec, run, hour, primary_base, ec, *, original_fetch=get):
        if spec in CORE_RANGE_FIELDS and '/ifs/0p25/oper/' in row.get('_base',primary_base):
            return self.wind_sample(ordinary,row,spec,run,hour,primary_base,ec,original_fetch=original_fetch)
        if spec[0]!='temp2':
            return ordinary(row,spec,run,hour)
        original=row.get('_base',primary_base)
        # Catch only the range request itself, never a decoder exception.
        try:
            blob=original_fetch(original+'.grib2',int(row['_offset']),int(row['_length']))
        except Exception as error:
            if not transient_range_failure(error):
                if isinstance(error,urllib.error.HTTPError) and (error.code in (401,403,429) or (error.headers and error.headers.get('Retry-After'))):
                    with self.lock:self.blocked=True
                raise
            suffix=f"{run:%Y%m%d}/{run:%H}z/ifs/0p25/oper/{run:%Y%m%d%H}0000-{hour}h-oper-fc"
            bases=tuple(origin+suffix for origin in IFS_ORIGINS)
            if primary_base!=bases[0] or original not in bases:
                raise
            # The original index row must independently be the same field.
            temperature_index_entry([row],run,hour)
            alternate=bases[1] if original in (bases[0],bases[2]) else bases[2]
            # Serial bounded recovery avoids a second in-flight request after
            # an explicit provider block; no alternate-origin fanout.
            with self.lock:
                if self.attempts>=MAX_TEMP2_ALTERNATES or self.blocked:
                    raise
                self.attempts+=1
                try:
                    body=self.fetch(alternate+'.index')
                    rows=[json.loads(line) for line in body.splitlines() if line.strip()]
                    selected=temperature_index_entry(rows,run,hour)
                    selected={**selected,'_base':alternate}
                    blob=self.fetch(alternate+'.grib2',selected['_offset'],selected['_length'])
                    validate_temperature_grib(blob,run,hour,ec)
                    result=ordinary(selected,spec,run,hour,blob=blob)
                except urllib.error.HTTPError as failure:
                    if failure.code in (401,403,429) or (failure.headers and failure.headers.get('Retry-After')):
                        self.blocked=True
                    raise
                print(f'IFS temperature range recovered at +{hour} via {alternate}.grib2',flush=True)
                return result
        return ordinary(row,spec,run,hour,blob=blob)


    def short_water_sample(self,ordinary,row,spec,run,hour,primary_base,ec,*,original_fetch=get):
        key=spec[0]
        if run.hour not in (6,18) or key not in SHORT_WATER_FIELDS:
            return ordinary(row,spec,run,hour)
        suffix=f"{run:%Y%m%d}/{run:%H}z/ifs/0p25/oper/{run:%Y%m%d%H}0000-{hour}h-oper-fc"
        bases=tuple(origin+suffix for origin in IFS_ORIGINS)
        original=row.get('_base',primary_base)
        if primary_base!=bases[0] or original not in bases:
            return ordinary(row,spec,run,hour)
        try:
            blob=original_fetch(original+'.grib2',int(row['_offset']),int(row['_length']))
        except Exception as error:
            if not transient_range_failure(error):
                if isinstance(error,urllib.error.HTTPError) and (error.code in (401,403,429) or (error.headers and error.headers.get('Retry-After'))):
                    with self.lock: self.blocked=True
                raise
            original_row=short_water_index_entry([row],run,hour,key)
            alternate=bases[1] if original in (bases[0],bases[2]) else bases[2]
            with self.lock:
                if key in self.short_water_attempts or self.blocked: raise
                self.short_water_attempts.add(key)
                try:
                    body=self.fetch(alternate+'.index')
                    rows=[json.loads(line) for line in body.splitlines() if line.strip()]
                    selected=short_water_index_entry(rows,run,hour,key,full=True)
                    if any(selected[k]!=original_row[k] for k in ('_offset','_length')):
                        raise ValueError('Alternate IFS-short range identity differs')
                    selected={**selected,'_base':alternate}
                    blob=self.fetch(alternate+'.grib2',selected['_offset'],selected['_length'])
                    validate_short_water_grib(blob,run,hour,ec,key)
                    result=ordinary(selected,spec,run,hour,blob=blob)
                except urllib.error.HTTPError as failure:
                    if failure.code in (401,403,429) or (failure.headers and failure.headers.get('Retry-After')):
                        self.blocked=True
                    raise
                print(f'IFS-short {key} range recovered at +{hour} via {alternate}.grib2',flush=True)
                return result
        return ordinary(row,spec,run,hour,blob=blob)


    def main_025_sample(self,ordinary,row,spec,run,hour,primary_base,ec,*,original_fetch=get):
        if run.hour not in (0,12) or spec not in MAIN_025_FIELDS:
            return ordinary(row,spec,run,hour)
        suffix=f"{run:%Y%m%d}/{run:%H}z/ifs/0p25/oper/{run:%Y%m%d%H}0000-{hour}h-oper-fc"
        bases=tuple(origin+suffix for origin in IFS_ORIGINS)
        original=row.get('_base',primary_base)
        if primary_base!=bases[0] or original not in bases:
            return ordinary(row,spec,run,hour)
        try:
            blob=original_fetch(original+'.grib2',int(row['_offset']),int(row['_length']))
        except Exception as error:
            if not transient_range_failure(error):
                if isinstance(error,urllib.error.HTTPError) and (error.code in (401,403,429) or (error.headers and error.headers.get('Retry-After'))):
                    with self.lock:self.blocked=True
                raise
            original_row=main_025_index_entry([row],run,hour,spec)
            alternate=bases[1] if original in (bases[0],bases[2]) else bases[2]
            with self.lock:
                # Preserve the existing two cloud retries; dew and rain each
                # get one bounded recovery. No fan-out or decoder retry.
                key=spec[0]
                if self.blocked or (key=='cloud' and self.cloud_attempts>=2) or (key!='cloud' and key in self.main_025_attempts):raise
                if key=='cloud':self.cloud_attempts+=1
                else:self.main_025_attempts.add(key)
                try:
                    body=self.fetch(alternate+'.index')
                    rows=[json.loads(line) for line in body.splitlines() if line.strip()]
                    selected=main_025_index_entry(rows,run,hour,spec,full=True)
                    if any(selected[k]!=original_row[k] for k in ('_offset','_length')):
                        raise ValueError('Alternate main IFS range identity differs')
                    total=max(r['_offset']+r['_length'] for r in rows)
                    selected={**selected,'_base':alternate}
                    blob=self.fetch(alternate+'.grib2',selected['_offset'],selected['_length'],expected_total=total)
                    validate_main_025_grib(blob,run,hour,ec,spec)
                    result=ordinary(selected,spec,run,hour,blob=blob)
                except urllib.error.HTTPError as failure:
                    if failure.code in (401,403,429) or (failure.headers and failure.headers.get('Retry-After')):
                        self.blocked=True
                    raise
                print(f'IFS main {key} range recovered at +{hour} via {alternate}.grib2',flush=True)
                return result
        return ordinary(row,spec,run,hour,blob=blob)


    def native_v10_sample(self,ordinary,row,spec,run,hour,primary_base,ec,*,original_fetch=get):
        # The actual 2027-01-01 00Z +12h failure exhausted the existing
        # transport on v10, while both official .1-degree SFC indexes and
        # their exact ranges were byte-identical. Do not mix resolutions,
        # pressure files, runs, lead times or arbitrary network destinations.
        suffix=f"{run:%Y%m%d}/{run:%H}z/ifs/0p1/oper/{run:%Y%m%d%H}0000-{hour}h-oper-fc-sfc"
        bases=tuple(origin+suffix for origin in IFS_ORIGINS)
        original=row.get('_base')
        if (spec!=('v10',1,0) or run.hour not in (0,12) or
                primary_base!=bases[0].removesuffix('-sfc').replace('/0p1/','/0p25/') or original not in bases):
            return ordinary(row,spec,run,hour)
        try:
            blob=original_fetch(original+'.grib2',int(row['_offset']),int(row['_length']))
        except Exception as error:
            if not transient_range_failure(error):
                if isinstance(error,urllib.error.HTTPError) and (error.code in (401,403,429) or (error.headers and error.headers.get('Retry-After'))):
                    with self.lock:self.blocked=True
                raise
            original_row=wind_index_entry([row],run,hour,param='10v',max_bytes=MAX_NATIVE_V10_BYTES)
            alternate=bases[1] if original in (bases[0],bases[2]) else bases[2]
            with self.lock:
                if self.blocked or self.native_v10_attempted:raise
                self.native_v10_attempted=True
                try:
                    body=self.fetch(alternate+'.index')
                    rows=[json.loads(line) for line in body.splitlines() if line.strip()]
                    selected=wind_index_entry(rows,run,hour,full=True,param='10v',max_bytes=MAX_NATIVE_V10_BYTES)
                    if any(selected[k]!=original_row[k] for k in ('_offset','_length')):
                        raise ValueError('Alternate native v10 range identity differs')
                    total=max(r['_offset']+r['_length'] for r in rows)
                    selected={**selected,'_base':alternate}
                    blob=self.fetch(alternate+'.grib2',selected['_offset'],selected['_length'],
                                    expected_total=total,max_bytes=MAX_NATIVE_V10_BYTES)
                    validate_wind_grib(blob,run,hour,ec,spec=spec,step=.1)
                    result=ordinary(selected,spec,run,hour,blob=blob)
                except urllib.error.HTTPError as failure:
                    if failure.code in (401,403,429) or (failure.headers and failure.headers.get('Retry-After')):
                        self.blocked=True
                    raise
                print(f'IFS native v10 range recovered at +{hour} via {alternate}.grib2',flush=True)
                return result
        return ordinary(row,spec,run,hour,blob=blob)

    def wind_sample(self,ordinary,row,spec,run,hour,primary_base,ec,*,original_fetch=get):
        # Only proven 0.25-degree IFS fields; native 0.1 and AI unchanged.
        param=CORE_RANGE_FIELDS[spec][0]
        suffix=f"{run:%Y%m%d}/{run:%H}z/ifs/0p25/oper/{run:%Y%m%d%H}0000-{hour}h-oper-fc"
        bases=tuple(origin+suffix for origin in IFS_ORIGINS)
        original=row.get('_base',primary_base)
        if primary_base!=bases[0] or original not in bases:
            return ordinary(row,spec,run,hour)
        try:
            blob=original_fetch(original+'.grib2',int(row['_offset']),int(row['_length']))
        except Exception as error:
            if not transient_range_failure(error):
                if isinstance(error,urllib.error.HTTPError) and (error.code in (401,403,429) or (error.headers and error.headers.get('Retry-After'))):
                    with self.lock:self.blocked=True
                raise
            original_row=wind_index_entry([row],run,hour,param=param)
            alternate=bases[1] if original in (bases[0],bases[2]) else bases[2]
            with self.lock:
                if self.blocked or param in self.core_attempts:raise
                self.core_attempts.add(param)
                if param=='10u':self.wind_attempts+=1
                try:
                    body=self.fetch(alternate+'.index')
                    rows=[json.loads(line) for line in body.splitlines() if line.strip()]
                    selected=wind_index_entry(rows,run,hour,full=True,param=param)
                    # Independently validate the alternate index. The original
                    # row and alternate layout must agree for the requested field.
                    if any(selected[k]!=original_row[k] for k in ('_offset','_length')):
                        raise ValueError('Alternate core field range identity differs')
                    selected={**selected,'_base':alternate}
                    if param=='10u':
                        blob=self.fetch(alternate+'.grib2',selected['_offset'],selected['_length'])
                    else:
                        total=max(r['_offset']+r['_length'] for r in rows)
                        blob=self.fetch(alternate+'.grib2',selected['_offset'],selected['_length'],expected_total=total)
                    validate_wind_grib(blob,run,hour,ec,spec=spec)
                    result=ordinary(selected,spec,run,hour,blob=blob)
                except urllib.error.HTTPError as failure:
                    if failure.code in (401,403,429) or (failure.headers and failure.headers.get('Retry-After')):
                        self.blocked=True
                    raise
                print(f'IFS {spec[0]} range recovered at +{hour} via {alternate}.grib2',flush=True)
                return result
        return ordinary(row,spec,run,hour,blob=blob)


    def cloud_sample(self,ordinary,row,spec,run,hour,primary_base,ec,*,original_fetch=get):
        # Only the actual failed 0.25-degree IFS field; native 0.1 and AI unchanged.
        suffix=f"{run:%Y%m%d}/{run:%H}z/ifs/0p25/oper/{run:%Y%m%d%H}0000-{hour}h-oper-fc"
        bases=tuple(origin+suffix for origin in IFS_ORIGINS)
        original=row.get('_base',primary_base)
        if primary_base!=bases[0] or original not in bases:
            return ordinary(row,spec,run,hour)
        try:
            blob=original_fetch(original+'.grib2',int(row['_offset']),int(row['_length']))
        except Exception as error:
            if not transient_range_failure(error):
                if isinstance(error,urllib.error.HTTPError) and (error.code in (401,403,429) or (error.headers and error.headers.get('Retry-After'))):
                    with self.lock:self.blocked=True
                raise
            original_row=cloud_index_entry([row],run,hour)
            alternate=bases[1] if original in (bases[0],bases[2]) else bases[2]
            with self.lock:
                if self.cloud_attempts>=2 or self.blocked:raise
                self.cloud_attempts+=1
                try:
                    body=self.fetch(alternate+'.index')
                    rows=[json.loads(line) for line in body.splitlines() if line.strip()]
                    selected=cloud_index_entry(rows,run,hour,full=True)
                    # Current official mirrors were proven byte-identical. Do
                    # not attempt a different layout for this newly enabled field.
                    # Always independently obtain offsets from the alternate index.
                    if any(selected[k]!=original_row[k] for k in ('_offset','_length')):
                        raise ValueError('Alternate cloud range identity differs')
                    selected={**selected,'_base':alternate}
                    blob=self.fetch(alternate+'.grib2',selected['_offset'],selected['_length'])
                    validate_cloud_grib(blob,run,hour,ec)
                    result=ordinary(selected,spec,run,hour,blob=blob)
                except urllib.error.HTTPError as failure:
                    if failure.code in (401,403,429) or (failure.headers and failure.headers.get('Retry-After')):
                        self.blocked=True
                    raise
                print(f'IFS cloud range recovered at +{hour} via {alternate}.grib2',flush=True)
                return result
        return ordinary(row,spec,run,hour,blob=blob)


def load_ingester():
    api=runpy.run_path(str(Path(__file__).with_name('ingest-ifs.py')))
    namespace=api['get'].__globals__
    namespace['get']=get
    api['get']=get
    ordinary_index=api['index']
    def index(run,hour):
        if namespace['PRODUCT']=='ifs':
            return combined_ifs_index(get,api['file_base'](run,hour))
        return ordinary_index(run,hour)
    namespace['index']=index
    api['index']=index
    ordinary_sample=api['sample']
    recovery=TemperatureRangeRecovery()
    def sample(row,spec,run,hour):
        if namespace['PRODUCT']=='ifs':
            if spec==('v10',1,0) and namespace['NATIVE_STEP']==.1 and run.hour in (0,12):
                return recovery.native_v10_sample(ordinary_sample,row,spec,run,hour,api['file_base'](run,hour),namespace['ec'])
            if (spec in (('dew',1,-273.15),('snowWater',1000,0)) and run.hour in (6,18)
                    and namespace['NATIVE_STEP'] in (None,.25)):
                return recovery.short_water_sample(ordinary_sample,row,spec,run,hour,api['file_base'](run,hour),namespace['ec'])
            if spec in MAIN_025_FIELDS and run.hour in (0,12) and namespace['NATIVE_STEP'] in (None,.25):
                return recovery.main_025_sample(ordinary_sample,row,spec,run,hour,api['file_base'](run,hour),namespace['ec'])
            if spec==('cloud',100,0) and namespace['NATIVE_STEP'] is None:
                return recovery.cloud_sample(ordinary_sample,row,spec,run,hour,api['file_base'](run,hour),namespace['ec'])
            return recovery.sample(ordinary_sample,row,spec,run,hour,api['file_base'](run,hour),namespace['ec'])
        return ordinary_sample(row,spec,run,hour)
    namespace['sample']=sample
    api['sample']=sample
    return api
