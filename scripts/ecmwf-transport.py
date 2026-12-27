"""Bounded ECMWF Open Data transport: validate exact ranges and retry transient failures."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import http.client
import json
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
    return api
