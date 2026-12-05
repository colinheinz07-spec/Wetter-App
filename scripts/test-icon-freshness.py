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
