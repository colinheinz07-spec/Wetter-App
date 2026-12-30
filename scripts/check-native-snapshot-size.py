"""Keep rolling weather payloads within the existing publication budget."""
import argparse
import json
import os
import shutil
from pathlib import Path


def check_size(root,limit=1_500_000_000):
    root=Path(root)
    files=sorted({*root.rglob('*.json'),*root.rglob('*.json.gz'),*root.glob('warning-bundle/*.zip')})
    size=sum(p.stat().st_size for p in files)
    points=sum(p.stat().st_size for p in files if p.name.startswith('point-'))
    print(f'Native snapshot: {len(files)} files, {size:,} bytes; location tiles {points:,}; limit {limit:,}',flush=True)
    if size>=limit:
        raise ValueError(f'Native payload {size:,} bytes exceeds the {limit:,}-byte budget')
    return size


def drop_optional_snow_event(root):
    """Remove only staged optional snow evidence, never verified map fields.

    This is before the generated snapshot's one Git commit; the metadata
    pointer is removed atomically with a same-directory os.replace, and the
    obsolete uncommitted evidence directory is removed before publication.
    """
    root=Path(root);manifest=root/'index.json';ledger=root/'snow-event'
    data=json.loads(manifest.read_text())
    if 'snowEventLedger' not in data and not ledger.exists():return False
    if ledger.exists():shutil.rmtree(ledger)
    if 'snowEventLedger' in data:
        data.pop('snowEventLedger');tmp=manifest.with_name('index.snow-event-omit.tmp')
        tmp.write_text(json.dumps(data,separators=(',',':')));os.replace(tmp,manifest)
    print('Optional regional IFS snow ledger omitted before sacrificing warning-bundle or rejecting native publication',flush=True)
    return True


def check_size_with_optional_snow_event(root,limit=1_500_000_000):
    try:return check_size(root,limit)
    except ValueError:
        if not drop_optional_snow_event(root):raise
        return check_size(root,limit)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('root')
    parser.add_argument('--drop-optional-snow-event',action='store_true')
    args=parser.parse_args()
    (check_size_with_optional_snow_event if args.drop_optional_snow_event else check_size)(args.root)
