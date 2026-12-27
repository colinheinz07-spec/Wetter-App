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
from urllib.error import HTTPError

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
# Legacy checksums verified by successful Dec 3 PR run 47114165333/job 144280548908.
legacy_hashes = {
    'd2': ('19a8458dee607e7cedbaa699e8d00d9f4d9cc65194c528689e1be934007b6b84', '38bc249764fe3faca4377976c53be76322827e5c178232edd2dfb9cfa92f13aa'),
    'eu': ('7d18f2080cac3794ca302260242ddbe18b34eae49dfde02e141bccd81f0a0659', 'ae5758747cea1bf5055938e27d0485077c3280d18bcccdab2bffdf0b2c59b3e7'),
    'obs': ('f6b3238b095ee86c15b2cd40f99e3134ffaa9623a834cd529a31887d64698afb', None),
}
# Separate exact current audit; explicit opt-in, not a forever PR dependency on
# replaceable generated branch history. Durable subset regression is in tests.
regression_pins = {
    'd2': '407cfe2543b5bffa1c838cdf5a36bf51fe2bc48c',
    'eu': '95973886e0801f0620b8f57f94affc92986f2c8d',
    'obs': '78c05790dfe0def343dc8a047d04943d7bd9e174',
}
regression_hashes = {
    'd2': ('b41264df1882093809b979ff45b040b2c4662c7ceeaf3241316196e3374348d4', '02f14e5e803b5610ffe0eef2c5a90980c2712cd4cce791372546ce26674c7ba2'),
    'eu': ('4d91101dad83607753000fa271ff5471eeb3b62cef2768b98983230381d36f0f', '0ac2d62c0d0248bcb572243255cd973431a6e91f5ad57836d26e462357b9cb97'),
    'obs': ('6f5a39d0c3697f8c3afe8bdffee47461bf65dbb59d03f90601e8ad7bb77d6976', None),
}
expected_model = {'d2': 'ICON-D2', 'eu': 'ICON-EU'}
# Share the actual archive producer contract, not an unrelated smaller cap.
archive_contract = runpy.run_path(str(Path(__file__).with_name('archive-point-qa.py')))
compressed_limits = {'d2': archive_contract['MAX_BYTES'], 'eu': archive_contract['MAX_BYTES'],
                     'obs': 3 * 1024 * 1024}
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


def validate_archive_contract(packet):
    # Strict producer schema, bounded count and retention. Full temporal,
    # coordinate, unit and lead validation remains in the existing scorer.
    if (packet.get('format') != archive_contract['SCHEMA']
            or packet.get('fields') != archive_contract['FIELDS']
            or packet.get('stations') != archive_contract['STATIONS']
            or not isinstance(packet.get('snapshots'), list)
            or not 1 <= len(packet['snapshots']) <= archive_contract['MAX_RUNS']):
        raise ValueError('Unexpected station archive producer contract')
    newest_capture = max(archive_contract['when'](s['capturedAt']) for s in packet['snapshots'])
    if any(archive_contract['when'](s['run']) < newest_capture - archive_contract['MAX_AGE']
           for s in packet['snapshots']):
        raise ValueError('Archive outside producer retention window')
    identities = [(archive_contract['when'](s['run']), archive_contract['when'](s['generated']))
                  for s in packet['snapshots']]
    if len(set(identities)) != len(identities):
        raise ValueError('Duplicate captured model run/generation')


def fetch(key, freeze, root, qa, pinned_regression=False):
    repo, branch, path = sources[key]
    if freeze:
        sha = pins[key]
    elif pinned_regression:
        sha = regression_pins[key]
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
    content = read(src, compressed_limits[key])
    if content[:2] != b'\x1f\x8b':
        raise ValueError(f'Expected gzip packet: {branch}')
    dest.write_bytes(content)
    packet, digest = qa['disk_packet'](dest)
    expected_hash = legacy_hashes[key] if freeze else regression_hashes[key] if pinned_regression else None
    if expected_hash is not None and digest != expected_hash[0]:
        raise ValueError(f'Pinned compressed archive SHA256 mismatch: {branch}')
    info = {'branch': branch, 'commit': sha, 'source': src, 'sha256': digest,
            'compressedBytes': dest.stat().st_size}
    if key in expected_model:
        index_bytes = read(base + '/point-index.json', 256 * 1024)
        index = json.loads(index_bytes)
        index_hash = hashlib.sha256(index_bytes).hexdigest()
        if expected_hash is not None and index_hash != expected_hash[1]:
            raise ValueError(f'Pinned point index SHA256 mismatch: {branch}')
        validate_archive_contract(packet)
        latest = max(packet['snapshots'], key=lambda x: (qa['ts'](x['run']), qa['ts'](x['generated'])))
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
        scores = qa['summarize'](rows)
        field_evidence = {f: ('measured' if scores['all'][f]['n'] > 0 else 'unscored-no-pairs')
                          for f in ('temp2', 'visibility', 'snowdepth')}
        result['models'][expected_model[key]] = {**info, 'archivedRuns': len(archive['snapshots']),
            'fixedArchiveSites': len(archive['stations']),
            'pairedSiteTimes': sum(bool(row['pairs']) for row in rows),
            'inputReadiness': readiness, 'excludedArchivedLeads': exclusions,
            'fieldEvidence': field_evidence, 'scores': scores}
    return result


def qa_status(result, benchmark):
    if not all(m['pairedSiteTimes'] > 0 for m in result['models'].values()):
        return 'insufficient-comparable-pairs'
    if not benchmark and (not result['verified2m']
            or result['observationPacketAgeSeconds'] > expiry_seconds
            or not all(m['inputReadiness']['freshness'] == 'within-limit'
                       and m['inputReadiness']['multipleCapturedRuns']
                       for m in result['models'].values())):
        return 'historical-scores-live-evidence-incomplete'
    if not benchmark and not all(all(v == 'measured' for v in m['fieldEvidence'].values())
                                 for m in result['models'].values()):
        return 'scored-partial-fields'
    return 'scored'


def known_legacy_unavailable(key, error):
    """Only proven historical missing refs are exempt from the legacy run.
    New pins, timeouts, redirects, authorization, malformed data and hash
    failures must still fail; no fallback to current forecast data.
    """
    if key not in ('d2', 'eu') or not isinstance(error, HTTPError) or error.code != 404:
        return False
    repo, _, path = sources[key]
    base = f'https://raw.githubusercontent.com/{owner}/{repo}/{pins[key]}'
    return error.geturl() in (f'{base}/{path}', f'{base}/point-index.json')


def legacy_missing_only(failures):
    return bool(failures) and all(known_legacy_unavailable(k, exc) for k, exc in failures.items())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--benchmark', action='store_true', help='Run the frozen, verified December 3 baseline')
    mode.add_argument('--pinned-regression', action='store_true',
                      help='Strict Dec 27 pinned source/hash audit; fail closed if unavailable')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    qa = runpy.run_path(str(Path(__file__).with_name('score-qa-station-forecasts.py')))
    as_of = (qa['ts']('2026-12-03T10:22:00Z') if args.benchmark else
             qa['ts']('2026-12-27T19:33:51Z') if args.pinned_regression else
             datetime.now(timezone.utc).timestamp())
    mode_name = ('historical-benchmark' if args.benchmark else
                 'pinned-source-regression' if args.pinned_regression else 'latest-public-archives')
    def emit(result):
        output = json.dumps(result, indent=2, allow_nan=False, ensure_ascii=False)
        args.out.write_text(output + '\n')
        print(output)
    try:
        if qa['MAX_INPUT'] != archive_contract['MAX_RAW_BYTES']:
            raise ValueError('Reader and producer decoded archive limits differ')
        with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(max_workers=3) as pool:
            jobs = {k: pool.submit(fetch, k, args.benchmark, Path(tmp), qa, args.pinned_regression) for k in sources}
            packets, failures = {}, {}
            for k, job in jobs.items():
                try:
                    name, packet = job.result()
                    packets[name] = packet
                except Exception as exc:
                    failures[k] = exc
            if failures:
                if args.benchmark and legacy_missing_only(failures):
                    emit({'format': 'wetternah-station-qa-run-v1',
                          'asOf': datetime.fromtimestamp(as_of, timezone.utc).isoformat(),
                          'mode': mode_name, 'qaStatus': 'legacy-benchmark-unavailable',
                          'unavailable': [{'key': k, 'ref': pins[k], 'httpStatus': 404,
                                           'source': exc.geturl()} for k, exc in failures.items()],
                          'priorSuccessfulRun': 47114165333, 'priorSuccessfulJob': 144280548908,
                          'forecastSkillConclusion': 'not-measured-in-this-run', 'models': {}})
                    raise SystemExit(3)
                raise ValueError('; '.join(f'Cannot verify {k}: {exc}' for k, exc in failures.items()))
            result = score(packets, qa, as_of, args.benchmark)
            result['mode'] = mode_name
    except Exception as exc:
        emit({'format': 'wetternah-station-qa-run-v1',
              'asOf': datetime.fromtimestamp(as_of, timezone.utc).isoformat(),
              'mode': mode_name,
              'qaStatus': 'unscored-input-or-scoring-failure', 'error': str(exc),
              'models': {}, 'forecastSkillConclusion': 'not-measured'})
        raise
    result['qaStatus'] = qa_status(result, args.benchmark)
    result['forecastSkillConclusion'] = 'see-sample-metrics; not a product acceptance'
    if args.benchmark:
        d2, eu = (result['models'][m]['scores']['all'] for m in ('ICON-D2', 'ICON-EU'))
        # Exact results for the three official observed hours used in A08.
        assert [x['temp2']['n'] for x in (d2, eu)] == [42, 42]
        assert [x['temp2']['mae'] for x in (d2, eu)] == [1.443, 1.310]
    if args.pinned_regression:
        # Exact source regression is PASS only if the expected numerical
        # evidence and explicit missing field status reproduce; QA coverage
        # remains partial, never misrepresented as live availability.
        for model, tmae, smae in (('ICON-D2', .799, 2.574), ('ICON-EU', .941, 2.964)):
            metrics = result['models'][model]['scores']['all']
            assert metrics['temp2']['n'] == 176 and metrics['temp2']['mae'] == tmae
            assert metrics['snowdepth']['n'] == 147 and metrics['snowdepth']['mae'] == smae
            assert metrics['visibility']['n'] == 0
        assert result['qaStatus'] == 'scored-partial-fields'
        result['numericalRegression'] = 'passed'
        emit(result)
        return
    emit(result)
    if result['qaStatus'] != 'scored':
        raise SystemExit(f"QA evidence incomplete: {result['qaStatus']}")


if __name__ == '__main__':
    main()
