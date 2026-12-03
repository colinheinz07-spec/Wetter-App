"""Bounded ECMWF Open Data transport: validate exact ranges and retry transient failures."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import http.client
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


def load_ingester():
    api=runpy.run_path(str(Path(__file__).with_name('ingest-ifs.py')))
    api['get'].__globals__['get']=get
    api['get']=get
    return api
