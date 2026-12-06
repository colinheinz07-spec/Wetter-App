"""Regression cases for hourly selection, freshness and monotonic publication."""
import datetime as dt
import runpy
from pathlib import Path

api = runpy.run_path(str(Path(__file__).with_name('ingest-icon.py')))
freshness = runpy.run_path(str(Path(__file__).with_name('icon-freshness.py')))
choose = lambda *args: freshness['select_hourly_run'](api, *args)
decision = lambda *args: freshness['forecast_publication_decision'](api, *args)
now = dt.datetime(2026, 12, 2, 20, 15, tzinfo=dt.timezone.utc)


def offers(model, cycle, variable):
    # Availability indexes only, never converted into weather values.
    runs = {'18': ('2026120218', 31), '15': ('2026120215', 48)}
    if cycle not in runs:
        return {}
    stamp, last = runs[cycle]
    return {(stamp, hour): 'source-entry' for hour in range(last + 1)
            if not ((variable == 'tot_prec' and hour == 0) or (cycle == '18' and variable == 'v_10m' and hour == 30))}


stamp, _, hours = choose('icon-d2', now, offers)
assert stamp == '2026120218' and hours == list(range(30)), (stamp, hours)


def stale(model, cycle, variable):
    return offers(model, cycle, variable) if cycle == '15' else {}


try:
    choose('icon-d2', now.replace(hour=22), stale)
except RuntimeError as err:
    assert 'stale' in str(err)
else:
    raise AssertionError('stale ICON-D2 run accepted')


def manifest(run, n, model='ICON-D2'):
    return {'model': model, 'run': run, 'hours': list(range(n))}


assert decision('icon-d2', None, stamp, hours) == 'publish'
assert decision('icon-d2', manifest('2026-12-02T15:00:00+00:00', 49), stamp, hours) == 'publish'
assert decision('icon-d2', manifest('2026-12-02T18:00:00+00:00', 29), stamp, hours) == 'publish'
assert decision('icon-d2', manifest('2026-12-02T18:00:00+00:00', 30), stamp, hours) == 'same-coverage-already-published'
assert decision('icon-d2', manifest('2026-12-02T18:00:00+00:00', 49), stamp, hours) == 'same-coverage-already-published'
assert decision('icon-d2', manifest('2026-12-02T21:00:00+00:00', 49), stamp, hours) == 'newer-already-published'
for invalid in [manifest('2026-12-02T18:00:00', 49), manifest('2026-12-02T18:00:00+00:00', 49, 'ICON-EU'), {**manifest('2026-12-02T18:00:00+00:00', 49), 'hours': [0, 3]}]:
    try:
        decision('icon-d2', invalid, stamp, hours)
    except ValueError:
        pass
    else:
        raise AssertionError('bad previous publication accepted')
eu_now = dt.datetime(2026, 12, 5, 13, 30, tzinfo=dt.timezone.utc)
def eu_offers(model, cycle, variable, incomplete=False):
    runs = {'09': ('2026120509', 51), '06': ('2026120506', 120)}
    if model != 'icon-eu' or cycle not in runs:
        return {}
    stamp, last = runs[cycle]
    return {(stamp,h): 'source-entry' for h in range(last + 1)
            if not (incomplete and cycle == '09' and variable == 'v_10m' and h == 48)}

eu_stamp, _, eu_hours = choose('icon-eu', eu_now, eu_offers)
assert (eu_stamp, eu_hours) == ('2026120509', list(range(49)))
incomplete_eu = lambda m,c,v: eu_offers(m,c,v,incomplete=True)
assert choose('icon-eu', eu_now, incomplete_eu)[0] == '2026120506'
assert api['choose_run']('icon-eu', range(49), now=eu_now, source=eu_offers)[0] == '2026120506'
assert api['choose_run']('icon-eu', range(121), now=eu_now, source=eu_offers)[0] == '2026120506'
print('PASS: freshest complete hourly prefix, genuine EU intermediate-cycle horizon, no gap filling, age limit and monotonic publication')


# Published upstream and point manifests observed on 6 Dec, independent workflows.
followup = lambda *args: freshness['pending_point_followup'](api, *args)
require = freshness['require_point_followup']
night = dt.datetime(2026, 12, 6, 20, 45, tzinfo=dt.timezone.utc)
source = {'model': 'ICON-D2', 'run': '2026-12-06T18:00:00+00:00',
          'generated': '2026-12-06T19:17:04.743724+00:00', 'maxHour': 48}
previous = manifest('2026-12-06T12:00:00+00:00', 49)
need = followup('icon-d2', source, previous, night)
assert need == ('2026120618', 48)
assert followup('icon-d2', source, manifest(source['run'], 49), night) is None
assert followup('icon-d2', source, manifest(source['run'], 48), night) == need
assert followup('icon-d2', source, manifest('2026-12-06T21:00:00+00:00', 28), night) is None
assert followup('icon-d2', source, previous, night + dt.timedelta(hours=4)) is None
require('icon-d2', need, '2026120618', list(range(49)))
require('icon-d2', need, '2026120621', list(range(28)))
for got_stamp, count in [('2026120615', 49), ('2026120618', 48)]:
    try:
        require('icon-d2', need, got_stamp, list(range(count)))
    except RuntimeError:
        pass
    else:
        raise AssertionError('older or shorter source accepted')
for bad in [{**source, 'model':'ICON-EU'}, {**source, 'maxHour':26}, {**source, 'maxHour':49},
            {**source, 'run':'2026-12-06T18:30:00+00:00'}, {**source, 'generated':'2026-12-06T21:00:00+00:00'}]:
    try:
        followup('icon-d2', bad, previous, night)
    except ValueError:
        pass
    else:
        raise AssertionError('bad upstream publication accepted')
eu_source = {'model':'ICON-EU', 'run':'2026-12-06T15:00:00+00:00',
             'generated':'2026-12-06T19:17:09.953423+00:00', 'maxHour':48}
assert followup('icon-eu', eu_source, manifest('2026-12-06T09:00:00+00:00',49,'ICON-EU'), night) == ('2026120615',48)
print('PASS: hourly surface follow-up targets authentic new manifests; dedup and source coverage verified')
