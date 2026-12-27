# Station QA – archival regression evidence and review-only recovery draft

## Historical QA evidence, preserved without substitution

Original run [47114165333](https://github.com/colinheinz07-spec/Wetter-App/actions/runs/47114165333), job [144280548908](https://github.com/colinheinz07-spec/Wetter-App/actions/runs/47114165333/job/144280548908) 2026-12-03 13:17:40 UTC: **Replay immutable station QA benchmark on pull requests** succeeded. This recorded result had as-of 2026-12-03T10:22:00+00:00, validated 2m comparison, source observation age53s. Below is a selected verbatim numerical/source extract from the original action result (not a replay or new score). Original assertions unchanged.

```json
{
  "asOf": "2026-12-03T10:22:00+00:00",
  "observationSource": {
    "branch": "mobile-observed-surface",
    "commit": "4af1b20d27ef0ec2d2a1c743a4d1ce002661b7db",
    "source": "https://raw.githubusercontent.com/colinheinz07-spec/Wetter-App-Mobile/4af1b20d27ef0ec2d2a1c743a4d1ce002661b7db/surface-observations.json.gz",
    "sha256": "f6b3238b095ee86c15b2cd40f99e3134ffaa9623a834cd529a31887d64698afb"
  },
  "models": {
    "ICON-D2": {
      "commit": "c1a884bae8ee7412f15561c9187b8a52410c9d9f",
      "sha256": "19a8458dee607e7cedbaa699e8d00d9f4d9cc65194c528689e1be934007b6b84",
      "pointIndexSHA256": "38bc249764fe3faca4377976c53be76322827e5c178232edd2dfb9cfa92f13aa",
      "pairedSiteTimes": 51,
      "all": {
        "sites": 17,
        "siteTimes": 51,
        "fieldSites": {
          "temp2": 14,
          "visibility": 14,
          "snowdepth": 13
        },
        "temp2": {
          "n": 42,
          "mae": 1.443,
          "bias": 0.648,
          "maxAbs": 6.6,
          "misses": 8,
          "falseAlarms": 2,
          "observedEvents": 12,
          "hits": 4
        },
        "visibility": {
          "n": 42,
          "mae": 13045.476,
          "bias": -1962.619,
          "maxAbs": 46060,
          "misses": 6,
          "falseAlarms": 3,
          "observedEvents": 12,
          "hits": 6
        },
        "snowdepth": {
          "n": 39,
          "mae": 1.469,
          "bias": -1.469,
          "maxAbs": 13
        }
      }
    },
    "ICON-EU": {
      "commit": "ff2e3060d45462a9c71d4bdfdf7015e0c8310459",
      "sha256": "7d18f2080cac3794ca302260242ddbe18b34eae49dfde02e141bccd81f0a0659",
      "pointIndexSHA256": "ae5758747cea1bf5055938e27d0485077c3280d18bcccdab2bffdf0b2c59b3e7",
      "pairedSiteTimes": 51,
      "all": {
        "sites": 17,
        "siteTimes": 51,
        "fieldSites": {
          "temp2": 14,
          "visibility": 14,
          "snowdepth": 13
        },
        "temp2": {
          "n": 42,
          "mae": 1.31,
          "bias": 0.981,
          "maxAbs": 5.3,
          "misses": 8,
          "falseAlarms": 0,
          "observedEvents": 12,
          "hits": 4
        },
        "visibility": {
          "n": 42,
          "mae": 15803.333,
          "bias": 2231.429,
          "maxAbs": 36910,
          "misses": 9,
          "falseAlarms": 0,
          "observedEvents": 12,
          "hits": 3
        },
        "snowdepth": {
          "n": 39,
          "mae": 1.631,
          "bias": -1.318,
          "maxAbs": 13
        }
      }
    }
  }
}
```

On 27 Dec exact D2/EU pinned commit refs, archive and point-index raw URLs gave HTTP404; authenticated GitHub Contents lookup independently returned 404 "No commit found for the ref" for those exact refs. Observation ref remains readable. Historical QA branches qa/a08-independent-station-score, qa/a09-station-verification, qa/a11-station-archive-readiness preserve test/documentation, not original raw benchmark files. QA artifact lists for runs 47114165333, 47271665674, 47297460920, 47431124247, 47571865979 all empty; job log contains original hashes/metrics but no binary input. No claim that original bytes can be reconstructed from scores. No replacement data under legacy identity.

If original exact inputs become available again, original checksums, manifest identity and numerical assertions must all pass. Until then an explicitly named legacy unavailable outcome is emitted **only** if all encountered fetch failures are HTTP404 at the two documented exact historical D2/EU URLs. Unauthorized requests, rate limits, timeouts, missing new refs, corrupt/bad checksum or mixed failures are fatal. Exit3 means unavailable, not PASS; existing PR run visibly records this outcome in job summary. Required deterministic numerical fixtures still run and fail on mismatch. The current immutable pin replay is separately invoked on opt-in manual existing QA workflow; if exact new pin bytes are absent or changed this test fails closed. It does not depend on decaying generated refs on every future PR. Existing daily scheduled live scoring remains unaltered in frequency, uses new bounded reader and separates partial/failed evidence from forecast-quality conclusions.

## Separate, durable deterministic current sample

Fixture scripts/fixtures/score-station-forecasts-real-20261227-subset.json (SHA256 4fa66f003b05ed0efd6d7b972f964d6b74ea304bcb94664670b095c26bd71234; source hashes and selection embedded). Public existing WetterNah point/observation archives are derived meteorological data from DWD ICON-D2/ICON-EU and DWD SYNOP. This is a small 9.5KB extracted actual-data replay for software regression, not a meteorological climatological validation; no synthetic outcomes, no full raw archive upload, no end-user data. Full compressed source hashes checked on read. Fixed station IDs 10113/10526/10961 and valid hours 12–19 UTC; only latest model run/generation captured no later than 11Z and covering 19Z, sampled max original lead, all original contiguous lead values of temp2/visibility/snowdepth for these sites retained. Exact source observation rows for same stations/times selected, non-scored metadata dropped; no values interpolated or regenerated. 17 observation rows, one selected snapshot/model. Actual scorer scored 17 site-times/3 sites, 11 temperature pairs/model with MAE0.682/0.500°C, 11 snowdepth pairs/model, 0 visibility pairs. These independently frozen subset metrics are compared exactly in the required test; fixture content hash and original source SHA metadata also checked. No claim of present-day validity, no claim visibility coverage achieved. The separately tested full Dec27 pin score was 176 temperatures and 147 snowdepth each, visible 0; partial quality remains explicit.

## Review and test status

First draft full local suite PASS and pinned full replay PASS for expected sample with explicit PARTIAL field evidence, preserved in prior commit. On the second draft the environment reattached read-only and lost old working files; compiled exact modified runner and in-memory scorer/producer, tested the newly added legacy 404 guard (non404 network/auth/hash controls), aggregate missing-only vs mixed failure, exact new pin missing always fails, actual deterministic subset hash and exact expected sample metrics PASS. Full on-disk newly combined test suite and actual workflow CI **not rerun**; no production dispatch, no PR/merge. Review approved draft and complete full tests before deployment. No forecast/threshold/source scheduling modifications.

Source data used only from the user's existing WetterNah public QA model and observation branches; attribution DWD, WetterNah native point processing. The private dashboard/access-boundary audit is not published here.
