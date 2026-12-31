# GFS categorical precipitation phase: endpoint vs. interval (P0)

Source: NOAA/NCEP GFS Open Data, native 0.25° GRIB2 from the AWS NOAA bucket. Source file paths use `gfs.20261231/{06,12}/atmos/gfs.t{06,12}z.pgrb2.0p25.fNNN` and matching .idx. Category 0/1/192 (rain), 193 (freezing rain), 194 (ice pellets), 195 (snow), surface type 1, each at two different GRIB step types. The original source includes both instantaneous and averaged records of the same category, in that order. The existing decoder assigns the latter to the same dictionary keys, silently overwriting the instantaneous fields.

## Evidence

Native Germany 53 × 40 cells, comparing exact raw NOAA record projections with the previously published original-raster packets, GFS 31 December 2026 06 UTC +39/+40/+41 and 12 UTC +6/+7/+8/+36. Every published categorical phase matched the average projection (14,840/14,840). The instantaneous field differed at 3,744 cells/leads: 358, 450, 548, 1,051, 315, 409 and 613 respectively. At +6h, rainfall total, temperature at two metres, ground temperature and gust were separately checked and matched their original packed values at 2,120/2,120 cells each. No observed-weather verification is implied.

An earlier candidate freezing-rain quantity attributed 0.1 mm to an interval whose bounding GFS phases were reportedly both freezing rain. The raw instantaneous phase code was actually 0 at each endpoint (native 14.5°E/48.5°N); the averages were 3. That previously proposed exact interval quantity is not established by the original evidence. Instantaneous zero is a **no categorical phase signal at the validity time**, not evidence of no precipitation during the preceding interval.

## Repair

Filter by exact GRIB parameter identity, surface, stepType=instant, startStep=endStep=forecast hour; do not use averages as endpoint observations. Require all four binary categories to be finite per cell. Missing categories remain absent, contradictory duplicate cells are unknown. Existing code precedence (including true concurrent rain+snow) remains unchanged; no amount, warning threshold, or time-window policy changes. Carry the explicit `ptypeBasis: gfs-phase-endstep-instant-v1` on new compact forecasts and the native map/point/extended point indices. Older products lack this marker; consumers must not silently interpret legacy interval averages as momentary phases. All independent quantities remain available. No same-cycle publication guard is changed; only a genuinely new eligible model cycle adopts the corrected algorithm.

## Regression fixture

`scripts/fixtures/noaa-gfs-phase-original-20261231.grib2.gz` contains 24 unmodified NOAA records, four instantaneous and four averaged per lead (12 UTC +6, 06 UTC +40 and +41). The accompanying expected JSON gzip contains individual original record SHA-256 digests, the raw combined SHA-256, native-grid bounds and independently projected instantaneous/averaged arrays. Tests run actual ecCodes decoding in both orders, verify byte-exact endpoint projections, demonstrate the disputed freezing endpoints, test missing/conflicting categories, genuine mix and the new map/point manifest/field transport. A separately asserted forecast interval quantity is outside the scope of this source repair.

Source code and tests only; productive adoption requires a subsequent complete natural GFS cycle, matching source/manifest and app/consumer checks. No new worker, source, expense, or Push action.
