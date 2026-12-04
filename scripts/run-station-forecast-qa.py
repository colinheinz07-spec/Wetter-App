"""Read-only, bounded QA run. Inputs are downloaded from immutable public refs."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import runpy
import tempfile
from urllib.request import HTTPRedirectHandler, Request, build_opener

owner = 'colinheinz07-spec'
sources = {
    'd2': ('Wetter-App', 'generated-points-icon-d2', 'qa-station-forecasts.json.gz'),
    'eu': ('Wetter-App', 'generated-points-icon-eu', 'qa-station-forecasts.json.gz'),
    'obs': ('Wetter-App-Mobile', 'mobile-observed-surface', 'surface-observations.json.gz'),
}
# Known height-qualified archive pairing, before the observation marker was
# introduced. The exception only applies to this exact historical benchmark.
pins = {
    'd2': 'c1a884bae8ee7412f15561c9187b8a52410c9d9f',
    'eu': 'ff2e3060d45462a9c71d4bdfdf7015e0c8310459',
    'obs': '4af1b20d27ef0ec2d2a1c743a4d1ce002661b7db',
}
expected_model = {'d2': 'ICON-D2', 'eu': 'ICON-EU'}
compressed_limits = {'d2': 512 * 1024, 'eu': 512 * 1024, 'obs': 3 * 1024 * 1024}
sha_pattern = r'[0-9a-f]{40}'
expiry_seconds = 3 * 3600
# Same run-age limits as the dispatcher for native point products. These
# describe the input to verification, not the skill of its forecasts.
point_run_max_age = {'d2': 6 * 3600, 'eu': 12 * 3600}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def read(url, bound):
    req = Request(url, headers={'User-Agent': 'WetterNah-station-verification',
                                'Accept': 'application/json, application/octet-stream'})
    with build_opener(NoRedirect()).open(req, timeout=16) as r:
        content = r.read(bound + 1)
    if len(content) > bound:
        raise ValueError(f'Input exceeds {bound} bytes: {url}')
    return content


def fetch(key, freeze, root, qa):
    repo, branch, path = sources[key]
    if freeze:
        sha = pins[key]
    else:
        ref = f'https://api.github.com/repos/{owner}/{repo}/git/ref/heads/{branch}'
        body = json.loads(read(ref, 8 * 1024))
        if body['ref'] != f'refs/heads/{branch}' or body['object']['type'] != 'commit':
            raise ValueError(f'Unexpected branch reference: {branch}')
        sha = body['object']['sha']
    if not isinstance(sha, str) or not re.fullmatch(sha_pattern, sha):
        raise ValueError(f'Bad source revision for {branch}')
    base = f'https://raw.githubusercontent.com/{owner}/{repo}/{sha}'
    src = f'{base}/{path}'
    dest = root / path if key == 'obs' else root / f'{key}.json.gz'
    dest.write_bytes(read(src, compressed_limits[key]))
    packet, digest = qa['disk_packet'](dest)
    info = {'branch': branch, 'commit': sha, 'source': src, 'sha256': digest}
    if key in expected_model:
        index_bytes = read(base + '/point-index.json', 256 * 1024)
        index = json.loads(index_bytes)
        index_hash = hashlib.sha256(index_bytes).hexdigest()
        latest = max(packet['snapshots'], key=lambda x: qa['ts'](x['run']))
        if (index['model'] != expected_model[key] or packet['model'] != index['model']
                or latest['run'] != index['run'] or latest['generated'] != index['generated']
                or latest['pointIndexSHA256'] != index_hash):
            raise ValueError(f'Archive snapshot does not match the published point index: {branch}')
        info.update(latestRun=index['run'], latestCapture=latest['capturedAt'], pointIndexSHA256=index_hash)
    return key, (packet, info)


def archive_readiness(key, archive, info, qa, as_of):
    run_age = as_of - qa['ts'](info['latestRun'])
    capture_age = as_of - qa['ts'](info['latestCapture'])
    limit = point_run_max_age[key]
    captured_runs = {
        s['run'] for s in archive['snapshots']
        if qa['ts'](s['run']) <= qa['ts'](s['capturedAt']) <= as_of
    }
    return {
        'latestRunAgeSeconds': round(run_age),
        'latestCaptureAgeSeconds': round(capture_age),
        'runAgeLimitSeconds': limit,
        'freshness': ('invalid-clock' if not run_age >= capture_age >= 0
                      else 'stale' if run_age > limit else 'within-limit'),
        'distinctCapturedRuns': len(captured_runs),
        'multipleCapturedRuns': len(captured_runs) > 1,
    }


def score(packets, qa, as_of, freeze):
    obs, obs_info = packets['obs']
    marker = obs.get('temperatureSensorHeightM')
    verified_2m = freeze or (type(marker) is int and marker == 2)
    if not verified_2m:
        print('::warning::2 m descriptor provenance unavailable; temperature/frost not scored.')
    index = qa['observation_index']([obs], as_of)
    if as_of - obs['generated'] > expiry_seconds:
        print('::warning::Observation packet is stale; historical pairs are not a live check.')
    result = {'format': 'wetternah-station-qa-run-v1',
              'asOf': datetime.fromtimestamp(as_of, timezone.utc).isoformat(),
              'observationPacketAgeSeconds': int(as_of - obs['generated']),
              'mode': 'historical-benchmark' if freeze else 'latest-public-archives',
              'verified2m': verified_2m, 'observationSource': obs_info, 'models': {},
              'limitations': ['Nearest native grid values on fixed station targets, not the complete displayed app forecast.',
                              'Observed light wind/visibility/frost are not atmospheric-regime labels or inferred fog.',
                              'Unequal/absent field pairs are recorded. No product modification or lead extrapolation.']}
    for key in expected_model:
        archive, info = packets[key]
        rows, exclusions = qa['matched_rows'](archive, index, as_of, verified_2m)
        readiness = archive_readiness(key, archive, info, qa, as_of)
        if not freeze:
            if readiness['freshness'] != 'within-limit':
                print(f"::warning::{expected_model[key]} point archive freshness: {readiness['freshness']}. "
                      'Historical scores do not verify current model supply.')
            if not readiness['multipleCapturedRuns']:
                print(f'::warning::{expected_model[key]} has fewer than two prospectively captured runs; '
                      'archive continuity is not established.')
        if not any(row['pairs'] for row in rows):
            print(f'::warning::{expected_model[key]} has no matched prospectively archived observations.')
        result['models'][expected_model[key]] = {**info, 'archivedRuns': len(archive['snapshots']),
            'fixedArchiveSites': len(archive['stations']),
            'pairedSiteTimes': sum(bool(row['pairs']) for row in rows),
            'inputReadiness': readiness, 'excludedArchivedLeads': exclusions, 'scores': qa['summarize'](rows)}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--benchmark', action='store_true', help='Run the frozen, verified December 3 baseline')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    qa = runpy.run_path(str(Path(__file__).with_name('score-qa-station-forecasts.py')))
    as_of = qa['ts']('2026-12-03T10:22:00Z') if args.benchmark else datetime.now(timezone.utc).timestamp()
    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(max_workers=3) as pool:
        jobs = [pool.submit(fetch, k, args.benchmark, Path(tmp), qa) for k in sources]
        result = score(dict(job.result() for job in jobs), qa, as_of, args.benchmark)
    if args.benchmark:
        d2, eu = (result['models'][m]['scores']['all'] for m in ('ICON-D2', 'ICON-EU'))
        # Exact results for the three official observed hours used in A08.
        assert [x['temp2']['n'] for x in (d2, eu)] == [42, 42]
        assert [x['temp2']['mae'] for x in (d2, eu)] == [1.443, 1.310]
    args.out.write_text(json.dumps(result, indent=2, allow_nan=False, ensure_ascii=False) + '\n')
    print(json.dumps(result, indent=2, allow_nan=False, ensure_ascii=False))


if __name__ == '__main__':
    main()
