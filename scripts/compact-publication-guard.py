"""Refuse stale or regressing compact forecast artifacts before staging."""
import datetime as dt
import json
from pathlib import Path
import subprocess
import sys

PRODUCTS={
    'ifs': ('IFS',240,19), 'ifs-short': ('IFS',90,16),
    'aifs': ('AIFS',360,16), 'aifs-ens-control': ('AIFS-ENS Control',360,16),
    'gfs': ('GFS',240,16),
}


def parse(meta, product):
    model, minimum, _ = PRODUCTS[product]
    run=dt.datetime.fromisoformat(meta['run'])
    generated=dt.datetime.fromisoformat(meta['generated'])
    horizon=meta['maxHour']
    if (meta['model']!=model or run.utcoffset() is None or generated.utcoffset() is None
            or type(horizon) is not int or horizon<minimum or generated<run):
        raise ValueError(f'{product}: invalid model identity, cycle or horizon')
    return run, generated, horizon


def decision(old, new, product, now):
    old_run, _, old_horizon=parse(old,product)
    run,generated,horizon=parse(new,product)
    if run>now or generated>now+dt.timedelta(minutes=5):
        raise ValueError(f'{product}: future release timestamps')
    if run<old_run or run==old_run and horizon<old_horizon:
        raise ValueError(f'{product}: forecast publication would regress')
    if now-run>dt.timedelta(hours=PRODUCTS[product][2]):
        raise ValueError(f'{product}: candidate model cycle is stale ({run.isoformat()})')
    return 'unchanged' if (run,horizon)==(old_run,old_horizon) else 'publish'


def main():
    product=sys.argv[1]
    path=f'data/{product}.meta.json'
    old=json.loads(subprocess.check_output(['git','show',f'HEAD:{path}']))
    new=json.loads(Path(path).read_text())
    print(decision(old,new,product,dt.datetime.now(dt.timezone.utc)))


if __name__=='__main__':main()
