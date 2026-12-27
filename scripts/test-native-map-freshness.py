"""Model-cycle and source-availability regression; fixture contains metadata only."""
import datetime as dt
from pathlib import Path
import runpy

a=runpy.run_path(str(Path(__file__).with_name('ingest-native-maps.py')))
now=dt.datetime.fromisoformat('2026-12-03T05:10:00+00:00')
full='\n'.join(a['GFS_CORE_INDEX']).encode()
calls=[]
def index(url):
    calls.append(url)
    if '/00/' in url and 'f384' in url:return b'TMP:2 m above ground'
    return full
def filename(run,h):return f'gfs.t{run:%H}z.f{h:03d}'
api={'BUCKET':'https://example.test','filename':filename,'get':index}
hours=a['germany_hours']('gfs')
run=a['choose_native_gfs'](api,hours,now)
assert str(run)=='2026-12-02 18:00:00+00:00'
assert len(calls)==4 and '/00/' in calls[0] and 'f384' in calls[-1]
assert a['publishable_cycle'](run,None,'gfs',now)
assert not a['publishable_cycle'](run,run.isoformat(),'gfs',now)
for candidate in (now+dt.timedelta(hours=1),now-dt.timedelta(hours=20),now.replace(tzinfo=None)):
    try:a['publishable_cycle'](candidate,None,'gfs',now)
    except ValueError:pass
    else:raise AssertionError('A stale, future or timezone-free map cycle was accepted')
assert max(hours)==384
print('PASS: non-regressing native maps, stale/future refusal, exact upstream terminal inventory, real +384 h contract')

# Recent archived IFS bytes can be used to smoke-test decoding and file layout,
# but that age exemption never applies to a full operational update.
historical=now-dt.timedelta(hours=21)
assert a['publishable_cycle'](historical,None,'ifs',now,smoke=True)
for old in (historical, now-dt.timedelta(hours=3)):
    try:a['publishable_cycle'](old,None,'ifs',now,minimum=(now-dt.timedelta(hours=2)).isoformat())
    except ValueError:pass
    else:raise AssertionError('Expired/too-old recovery run was allowed')
assert a['publishable_cycle'](now,None,'ifs',now,minimum=now.isoformat())
print('PASS: strictly bounded production recovery; archive age only in decode smoke')


from urllib.error import HTTPError

ready=a['choose_ready_native_ifs']
cycle=now.replace(hour=0,minute=0,second=0,microsecond=0)
previous=cycle-dt.timedelta(hours=12)
core={'temp2','wind','rainTotal'}
seen=[]
waited=[]
def source(run,h):
    seen.append((run,h))
    if h==12 and not waited:
        raise HTTPError('https://example.test/ifs.index',404,'Not Found',{},None)
    return [(None,(key,)) for key in (core-{'rainTotal'} if h==0 else core)]
def frame(): pass
api=dict(frame=frame,CORE=core,selected=lambda rows:iter(rows))
index=source
assert ready(api,[0,12,24],previous.isoformat(),now=lambda:now,wait=waited.append)==cycle
assert waited==[60]
assert seen==[(cycle,24),(cycle,0),(cycle,12),(cycle,12)],seen
assert index(cycle,12)==source(cycle,12)
seen.clear()
waited.clear()
index=source
assert ready(api,[0,12,24],cycle.isoformat(),now=lambda:now,wait=waited.append)==cycle
assert not seen and not waited

# Persistently partial middle inventory: only retry that lead; no complete prior
# when the manual floor requests this run. After 3 reads, fail, never write.
def partial(run,h):
    seen.append((run,h))
    fields=core-{'wind'} if h==12 else core
    return [(None,(key,)) for key in fields]
index=partial
try:
    ready(api,[0,12,24],previous.isoformat(),cycle.isoformat(),now=lambda:now,wait=waited.append)
except RuntimeError:
    pass
else:
    raise AssertionError('Accepted incomplete IFS cycle')
assert waited==[60,120]
assert seen==[(cycle,24),(cycle,0),(cycle,12),(cycle,12),(cycle,12)],seen
print('PASS: IFS complete preflight, delayed lead retry, cache reuse, strict floor and same-cycle no-op')

# Product provenance is metadata only; it must not alter the regular-grid
# transport contract or leak onto the products whose source grids are regular.
from tempfile import TemporaryDirectory
Maps=a['Maps']
with TemporaryDirectory() as work:
    writer=Maps(Path(work)/'icon','ICON-D2',now.isoformat(),[0])
    original=dict(writer.meta)
    writer.record_icon_source_grid(None)
    assert writer.meta==original and 'sourceGrid' not in writer.points.meta
    source={'type':'unstructured_grid','uuid':'c6b12daa91ad64045b26c1b6452a2a20',
            'mapping':'nearest-cell-center','maxDistanceKm':2.6}
    writer.record_icon_source_grid(source)
    assert writer.meta['sourceGrid']==writer.points.meta['sourceGrid']==source
    assert {k:v for k,v in writer.meta.items() if k!='sourceGrid'}==original
    assert 'grid' not in writer.points.meta
    bad=({'uuid':'unknown'},{'mapping':'bilinear'},{'maxDistanceKm':float('nan')},
         {'maxDistanceKm':True},{'maxDistanceKm':-1})
    for override in bad:
        try:writer.record_icon_source_grid({**source,**override})
        except ValueError:pass
        else:raise AssertionError('Malformed ICON provenance accepted')
    other=Maps(Path(work)/'ifs','IFS',now.isoformat(),[0],points=False)
    try:other.record_icon_source_grid(source)
    except ValueError:pass
    else:raise AssertionError('Non-ICON model accepted ICON provenance')
print('PASS: explicit ICON map and point remap provenance without schema changes')

# Exact same IFS cycle and resolution on official mirror; index offsets must
# always point to the matching payload. All mirrors missing or an explicit limit stays fail closed.
from http.client import RemoteDisconnected
native_index=a['ecmwf_high_index']
primary='https://data.ecmwf.int/forecasts/'
mirror='https://storage.googleapis.com/ecmwf-open-data/'
secondary='https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com/'
def native_base(run,h):
    return primary+f'{run:%Y%m%d}/{run:%H}z/ifs/0p25/oper/{run:%Y%m%d%H}0000-{h}h-oper-fc'
calls=[]
def index_fetch(url):
    calls.append(url)
    if url.startswith(primary) and url.endswith('-sfc.index'):
        raise RemoteDisconnected('connection dropped')
    return b'{"_offset":42,"_length":10}'
rows=native_index({'file_base':native_base,'get':index_fetch},cycle,360)
assert len(calls)==3 and calls[1].startswith(mirror)
assert rows[0]['_base']+'.index'==calls[1] and rows[1]['_base']+'.index'==calls[2]
assert all('/0p1/oper/' in row['_base'] and '-360h-' in row['_base'] for row in rows)
calls=[]
def index_fetch_lag(url):
    calls.append(url)
    if url.startswith(primary):raise HTTPError(url,503,'unavailable',{},None)
    if url.startswith(mirror):raise HTTPError(url,404,'replication lag',{},None)
    return b'{"_offset":42,"_length":10}'
rows=native_index({'file_base':native_base,'get':index_fetch_lag},cycle,360)
assert len(calls)==6 and all(row['_base'].startswith(secondary) for row in rows)
for status in (401,403,404,429):
    calls=[]
    def refused(url):
        calls.append(url)
        raise HTTPError(url,status,'refused',{},None)
    try:native_index({'file_base':native_base,'get':refused},cycle,360)
    except HTTPError as error:assert error.code==status
    else:raise AssertionError('Refused source was treated as successful')
    assert len(calls)==(3 if status==404 else 1)
print('PASS: native IFS exact official mirrors, all missing or rate-limited data stays fail closed')

# A short cycle can grow, but cannot overwrite the long branch or offer
# incomplete inventory. Check the release gate against both source horizons.
short=a['choose_ready_native_ifs_short']
t=dt.datetime.fromisoformat('2026-12-12T15:15:00+00:00')
short_run=t.replace(hour=6,minute=0)
last_run=short_run-dt.timedelta(hours=12)
def check_short(last,prior=None,previous_lead=None,*,germany=True,gap=None,partial=None,disconnect=None):
    seen=[]
    def index_func(run,h):
        seen.append((run,h))
        if h==disconnect:
            raise RemoteDisconnected('unconfirmed inventory')
        if run!=short_run or h>last or h==gap:
            raise HTTPError('https://example.test/ifs.index',404,'Not Found',{},None)
        fields=core-{'rainTotal'} if h==0 else core-{'wind'} if h==partial else core
        return [(None,(key,)) for key in fields]
    globals()['index']=index_func
    answer=short(api,germany,prior,previous_lead,now=t)
    assert all(r.hour in (6,18) and r.utcoffset()==dt.timedelta(0) for r,h in seen)
    return answer,seen
full,seen=check_short(144)
assert full==(short_run,list(range(0,145,3)))
assert len(seen)==49 and len(set(seen))==49
assert check_short(90,last_run.isoformat(),90)[0]==(short_run,list(range(0,91,3)))
assert check_short(144,short_run.isoformat(),90)[0][1][-1]==144
assert check_short(144,short_run.isoformat(),144)==((short_run,None),[])
assert check_short(90,short_run.isoformat(),144)==((short_run,None),[])
assert check_short(120)[0][1]==list(range(0,121,3))
assert check_short(144,gap=135)[0][1][-1]==132
assert check_short(144,partial=135)[0][1][-1]==132
assert check_short(144,short_run.isoformat(),138,gap=135)[0]==(short_run,None)
try:check_short(144,gap=33)
except RuntimeError:pass
else:raise AssertionError('Noncontiguous lead coverage accepted')
try:check_short(144,disconnect=135)
except RemoteDisconnected:pass
else:raise AssertionError('Unconfirmed upstream inventory accepted')
assert check_short(144,germany=False)[0]==(short_run,list(range(0,91,6)))
try:check_short(144,'2026-12-12T07:00:00+01:00')
except ValueError:pass
else:raise AssertionError('Non-UTC IFS date accepted')
print('PASS: short-cycle UTC, exact complete coverage, independent main branch, no regression, monotonic same-cycle extension')
