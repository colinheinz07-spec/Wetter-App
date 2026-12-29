# DMAX/GeoColour focused importer evidence — 2026-12-29
Inert evidence, not installed. Base source at 9c8feb305c237307ea4b492f909f3aa4ab69621f, Git blob 4145ef84de481eb104289cb9a874bc0b40b7a37a; workflow blob 28458ca8fc066b66fa93fb867e3aa0bc9c53cfe1 unchanged.

Observed in live Mobile: DMAX source data had actual observation 02:25Z at ~03:41Z (76 min); UI correctly rejected >60 min and displayed no valid current image. Scheduled run 52433967172 started 02:33:17Z; previous runs 28 Dec 19:29,08:51,01:40 despite nominal 10 min. **This patch cannot fix job scheduling**. Existing producer re-fetches equal/older source image from directory/capabilities and can regress timestamps; geometric eligibility alone allows all-nodata DMAX as transparent. These are code-confirmed defects, reproduced offline, not proof that the actual old live frame contained nodata.

Scope: same importer, same data file schema and sources. Compare metadata time before binary GET; skip equal/older, never download old fallback after newer fails. Explicit source_no_recent / no_newer / source_error / new; candidate selectedTime and actual freshness, not a claim of publication. Qualified undetect and finite measured coverage separate from nodata; all-nodata fails, all-undetect transparent valid; existing dBZ colors/thresholds unchanged. Retain prior true timestamp even if stale; consumer freshness policy unchanged. With all stale the job fails and leaves file untouched; with one valid source the other remains individually diagnosed and last valid image retained. No retiming. Source error logs remain available while a healthy independent product can publish. Existing git workflow concurrency and rebase/push lease protection unchanged.

Testing: 24 controlled assertions, Python3+NumPy 2.3.5+Pillow 13.0.0. In-memory synthetic HDF5/identity-projection doubles: h5py and pyproj not installed, no genuine HDF5 binary decoding, no real georeferencing validation, no live-source download, no candidate browser/API deployment and no CI. Tests compare old implementation for equal download and all-nodata acceptance and verify candidate no duplicate binary calls, stale/failure separation, all-undetect, mixed nodata, 60 dBZ unchanged, monotonic guard and independent recovery. Existing partial pixel-level coverage remains transparent (no new quality mask contract); accurate source HDF5 timestamps and actual provider WMS time verification beyond metadata require field validation. Equal-time corrected replacement products deliberately ignored; distinct versioned correction semantics would require explicit later design. Stale products retain original timestamp in schema 1; current Mobile checks age, legacy consumers not exhaustively audited. No Worker or cron changes. No proof of 5-minute or public production availability.

Offline test from a checkout (copy patch from this evidence branch; keep source from pinned base):
```
git show 9c8feb305c237307ea4b492f909f3aa4ab69621f:scripts/ingest-live-imagery.py > /tmp/imagery-old.py
git apply docs/evidence/live-imagery-monotone-20261229/ingest.patch
python3 docs/evidence/live-imagery-monotone-20261229/test-imagery-fixtures.py /tmp/imagery-old.py scripts/ingest-live-imagery.py
```
Base SHA256: 19c1b635501c9b132cb35e6e6a4cf834e3fca9f83acd2a3f24522d56de1cd0ac  
Candidate SHA256: d1eb1b54db4084246f86148e1f7dafa05b29621abc16eb5cab26e9ae375783b7
