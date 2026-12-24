"""Run the workflow matrix planner without scheduling or importing anything."""
from pathlib import Path
import json
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch
src=Path('.github/workflows/native-maps.yml').read_text()
raw=src.split('python - <<\'PY\' >> "$GITHUB_OUTPUT"',1)[1].split('          PY',1)[0].strip('\n')
program='\n'.join(line[10:] for line in raw.splitlines())
def jobs(event,cron='',product='',products=''):
    out=StringIO()
    with patch.dict('os.environ',{'EVENT':event,'CRON':cron,'PRODUCT':product,'PRODUCTS':products}),redirect_stdout(out):
        exec(program,{})
    return {(r['model'],r['suffix']) for r in json.loads(out.getvalue().split('=',1)[1])['include']}
all_products=jobs('pull_request')
mixed=jobs('schedule','25 1,7,13,19 * * *')
ifs=jobs('schedule','17 4,10,16,22 * * *')
gfs_de=jobs('schedule','47 5,11,17,23 * * *')
assert len(all_products)==12 and len(mixed)==9
assert ifs=={('ifs',''),('ifs','-de')}
assert gfs_de=={('gfs','-de')}
assert jobs('workflow_dispatch',product='gfs-de')==gfs_de
assert ('gfs','') in mixed
assert len(mixed|ifs|gfs_de)==len(mixed)+len(ifs)+len(gfs_de)==len(all_products)
assert mixed|ifs|gfs_de==all_products
assert '${{ matrix.model }}${{ matrix.suffix }}' in src and 'cancel-in-progress: false' in src
print('PASS: unchanged products and aggregate daily lane budget; dedicated regional GFS schedule, isolated from global and IFS; existing per-product lock preserved')

assert jobs('workflow_dispatch',product='gfs-de',products='["gfs-de","ifs-de","icon-d2-de"]')=={('gfs','-de'),('ifs','-de'),('icon-d2','-de')}
for bad in ['[]','["gfs-de","gfs-de"]','["gfs-de","fake"]','["ifs-de","gfs-de"]']:
    try:
        jobs('workflow_dispatch',product='gfs-de',products=bad)
    except SystemExit:
        pass
    else:
        raise AssertionError('Invalid native batch accepted: '+bad)
# Bundle-only is not an import of fresh source data or another cron.
def bundle_jobs(value):
    out=StringIO()
    with patch.dict('os.environ',{'EVENT':'workflow_dispatch','CRON':'','PRODUCT':'gfs-de','PRODUCTS':'["gfs-de","ifs-de"]','BUNDLE_ONLY_PRODUCTS':value}),redirect_stdout(out):
        exec(program,{})
    return [(r['model'],r['suffix'],r['bundleOnly']) for r in json.loads(out.getvalue().split('=',1)[1])['include']]
assert bundle_jobs('["gfs-de"]')==[('ifs','-de',False),('gfs','-de',True)]
for invalid in ['["icon-d2-de"]','["gfs"]','["gfs-de","gfs-de"]','[1]','{}']:
    try:bundle_jobs(invalid);raise AssertionError('invalid bundle-only batch accepted')
    except SystemExit:pass
assert 'name: import (${{ matrix.model }}${{ matrix.suffix == \'-de\' && \', -de\' || \'\' }})' in src
assert 'Backfill exact existing regional warning transport' in src and "matrix.suffix == '-de'" in src
assert 'continue-on-error: true' in src
print('PASS bundle-only matrix limited to selected regional lanes; old job names and optional final backfill')
