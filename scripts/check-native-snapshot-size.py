"""Keep rolling weather payloads within the existing publication budget."""
import argparse
import json
import hashlib
import re
import zipfile
import zlib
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


def digest(path):
    with Path(path).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()


def atomic_json(path,data):
    path=Path(path);tmp=path.with_name(path.name+'.tmp');tmp.write_text(json.dumps(data,separators=(',',':')));os.replace(tmp,path)


def drop_optional_snow_event(root):
    """Remove only staged optional evidence, preserving exact bundle binding.

    The bundle has copies of original map fields only, never snow-event data.
    Rebind its manifest only if it matched the exact prior native manifest.
    A stale/unreadable bundle must never be blessed by an index rewrite.
    """
    root=Path(root);manifest=root/'index.json';ledger=root/'snow-event';bundle=root/'warning-bundle'/'index.json'
    data=json.loads(manifest.read_text())
    if 'snowEventLedger' not in data and not ledger.exists():return False
    if ledger.exists():shutil.rmtree(ledger)
    if 'snowEventLedger' in data:
        previous=digest(manifest);data.pop('snowEventLedger'); bound=None
        if bundle.exists():
            try:
                candidate=json.loads(bundle.read_text())
                if candidate.get('nativeManifestSha256')==previous and (candidate.get('run'),candidate.get('generated'))==(data.get('run'),data.get('generated')):bound=candidate
            except (OSError,ValueError,TypeError):pass
        atomic_json(manifest,data)
        if bound is not None:
            bound['nativeManifestSha256']=digest(manifest);atomic_json(bundle,bound)
    print('Optional regional snow ledger omitted before sacrificing warning-bundle or rejecting native publication',flush=True)
    return True


def require(condition):
    if not condition:raise ValueError('D2 budget proof invalid')


def d2_net_budget(root):
    """Verify actually staged bytes; if insufficient, drop only the optional proof."""
    root=Path(root);manifest=root/'index.json';data=json.loads(manifest.read_text());pointer=data.get('snowEventLedger',{})
    if pointer.get('product')!='native-d2-hourly-snow-proof-v1':return True
    try:
        require(data.get('model')=='ICON-D2' and pointer['path']=='snow-event/point-index.json')
        ledger=root/'snow-event';index=ledger/'point-index.json'
        require(digest(index)==pointer['indexSha256'])
        tiles=list(ledger.glob('point-*.json.gz'));size=sum(p.stat().st_size for p in tiles)+index.stat().st_size
        require(tiles and size==pointer['compressedBytes'] and size<=8*1024*1024 and all(p.stat().st_size<=256*1024 for p in tiles))
        meta=json.loads(index.read_text());inventory=meta['tiles']
        require(set(inventory)=={p.name[6:-8] for p in tiles})
        for p in tiles:require(inventory[p.name[6:-8]]==[p.stat().st_size,digest(p)])
        margin=600_000;extra=len(json.dumps({'snowEventLedger':pointer},separators=(',',':')).encode())+2
        source={};saved=0
        for name,old,new,sha,crc in pointer['compressionProof']:
            require(re.fullmatch(r'(?:[0-9]|[1-3][0-9]|4[0-8])-(?:snowConTotal|snowGspTotal|temp2|ww|rainTotal|tground)\.json\.gz',name) and name not in source)
            require(type(old)==type(new)==int and 0<new<=old and type(crc)==int and 0<=crc<=0xffffffff)
            raw=(root/name).read_bytes()
            require(len(raw)==new and hashlib.sha256(raw).hexdigest()==sha and zlib.crc32(raw)&0xffffffff==crc)
            source[name]=(old,new,crc);saved+=old-new
        require(source)
        if saved>=size+extra+margin:return True
        bundle=root/'warning-bundle'/'index.json'
        b=json.loads(bundle.read_text())
        require(b['nativeManifestSha256']==digest(manifest) and (b['run'],b['generated'])==(data['run'],data['generated']))
        seen=set();duplicate_saved=0
        for item in b['shards']:
            name=item['file']
            require(re.fullmatch(r'[0-9]{3}\.zip',name))
            path=bundle.parent/name
            require(path.stat().st_size==item['bytes'] and digest(path)==item['sha256'])
            with zipfile.ZipFile(path) as z:
                require(z.namelist()==item['members'] and len(z.namelist())==len(set(z.namelist())))
                for info in z.infolist():
                    if info.filename in source:
                        old,new,crc=source[info.filename]
                        require(info.filename not in seen and info.compress_type==zipfile.ZIP_STORED and info.file_size==info.compress_size==new and info.CRC==crc)
                        seen.add(info.filename);duplicate_saved+=old-new
        require(saved+duplicate_saved>=size+extra+margin)
        print('D2 snow proof net payload reserve:',saved+duplicate_saved-size-extra,'bytes',flush=True)
        return True
    except (AssertionError,OSError,ValueError,KeyError,TypeError,zipfile.BadZipFile) as error:
        print('Optional D2 snow proof lacks verified net byte reserve:',type(error).__name__,flush=True)
        return False


def check_size_with_optional_snow_event(root,limit=1_500_000_000):
    if not d2_net_budget(root):drop_optional_snow_event(root)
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
