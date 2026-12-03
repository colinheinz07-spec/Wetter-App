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
