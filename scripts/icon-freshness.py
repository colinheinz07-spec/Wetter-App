"""Select fresh hourly ICON data without restarting unrelated importers."""
import datetime as dt

HOURLY_RUN_AGE = {"icon-d2": dt.timedelta(hours=6), "icon-eu": dt.timedelta(hours=12)}


def select_hourly_run(api, model, now=None, source=None):
    """Use the newest complete 28-step prefix and extend only across real data."""
    now = now or dt.datetime.now(dt.timezone.utc)
    stamp, offers = api['choose_run'](model, range(28), now=now, source=source, eu_hourly=(model=='icon-eu'))
    run = dt.datetime.strptime(stamp, "%Y%m%d%H").replace(tzinfo=dt.timezone.utc)
    if now - run > HOURLY_RUN_AGE[model]:
        raise RuntimeError(f"{model}: newest complete hourly initialization {run.isoformat()} is stale")
    last = 27
    while last < 48 and all((stamp, last + 1) in offers[v] for v in api['VARIABLES']):
        last += 1
    return stamp, offers, list(range(last + 1))


def forecast_publication_decision(api, model, previous, stamp, hours):
    """Never replace a newer rolling publication or shorten the same cycle."""
    if previous is None:
        return "publish"
    run = dt.datetime.strptime(stamp, "%Y%m%d%H").replace(tzinfo=dt.timezone.utc)
    try:
        old_run = dt.datetime.fromisoformat(previous["run"])
        old_hours = previous["hours"]
        if (previous.get("model") != api['MODELS'][model]["name"] or old_run.utcoffset() is None
                or len(old_hours) < 28 or len(old_hours) > 49 or old_hours != list(range(len(old_hours)))):
            raise ValueError("unexpected model, UTC time or hourly coverage")
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"{model}: invalid previous publication manifest") from exc
    if old_run > run:
        return "newer-already-published"
    if old_run == run and len(old_hours) >= len(hours):
        return "same-coverage-already-published"
    return "publish"



def pending_point_followup(api, model, source, previous, now=None):
    """Use only the committed, audited compact manifest; never event artifacts."""
    now = now or dt.datetime.now(dt.timezone.utc)
    try:
        run = dt.datetime.fromisoformat(source["run"])
        generated = dt.datetime.fromisoformat(source["generated"])
        last = source["maxHour"]
        if (source["model"] != api["MODELS"][model]["name"] or run.utcoffset() != dt.timedelta(0)
                or generated.utcoffset() != dt.timedelta(0)
                or run != run.replace(minute=0, second=0, microsecond=0)
                or not run <= generated <= now or type(last) is not int or not 27 <= last <= 48):
            raise ValueError("unexpected source model, UTC timestamps or coverage")
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"{model}: invalid hourly surface publication manifest") from exc
    if now - run > HOURLY_RUN_AGE[model]:
        return None
    stamp = run.strftime("%Y%m%d%H")
    hours = list(range(last + 1))
    if forecast_publication_decision(api, model, previous, stamp, hours) != "publish":
        return None
    return stamp, last


def require_point_followup(model, required, stamp, hours):
    """Publish only a revalidated cycle at least as new as the trigger."""
    expected, last = required
    if stamp < expected or (stamp == expected and hours[-1] < last):
        raise RuntimeError(f"{model}: revalidated point source {stamp} +{hours[-1]} is behind published hourly surface {expected} +{last}")
