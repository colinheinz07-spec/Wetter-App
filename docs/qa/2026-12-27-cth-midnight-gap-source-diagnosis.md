# CTH exact midnight archive gap – read-only original source diagnosis 27 Dec 2026

Separate source-quality evidence, not a meteorological product modification. The current immutable archive index `be32f15268365230ea7a5b29d240d73ba6c70949` had a missing listed time 27 Dec 00:00 UTC between 26 Dec 23:50 and 27 Dec 00:10; corresponding exact archive object `1798329600.cth.json.gz` authenticated GET returned 404. One bounded read-only check of the actual DWD producer directory returned 289 filename timestamps incl. `CTHin202612270000nEU.nc.bz2` and both neighbors. There was no claim that listing implies meteorological usability.

One targeted GET of exact original official CTH source, checked **2026-12-27T20:13:27.278686Z**:
- URL: https://opendata.dwd.de/weather/satellite/clouds/CTH/CTHin202612270000nEU.nc.bz2
- Nominal validity: 2026-12-27T00:00:00Z.
- Compressed byte count **980147**; SHA256 **07aae8c0c5b6d67631acd67a6c5c8d4e39889f1e3d742469be9d8c13233b2ba8**.
- Bounded BZ2 precheck decoded **5,986,852** bytes (32 MiB transfer /64 MiB decoded caps). No source file or derived frame written to app/data storage.
- Actual unchanged existing producer validation `scripts/ingest-satellite-cloud.py` from Mobile reviewed source `7526719261f1f87cd8f9344cf5e49ba8d4525659`, called at actual UTC verification time with archive's existing 26h retention. Used temporarily installed official PyPI netCDF4 1.7.6 and cftime 1.6.7; no application dependency/environment change.
- **Decoder rejected with ValueError: Uniform opaque CTH placeholder.** The producer condition rejects exactly a continent-scale (>1 million) wholly 100%-opaque raster, not real variable cloudiness or a meteorological threshold. No bypass or invented frame.

Hence the *currently* retrieved exact original is invalid and must not be filled into the archive, even though its filename is available. This is a legitimate quality-gate rejection and an example of a quality-status gap, not a confirmed internal import problem. Historical availability and exact bytes served at midnight were not independently recorded, so this is not a timeline proof of original failure at that hour. No cause attributed to the pending[:8] backlog; no recovery path for invalid source recommended. Never convert to clear sky or interpolate a supposedly observed timestamp. Expose absence/invalid quality status in existing evidence ledger; a real later corrected source must pass the same validator.

No neighboring full-source downloads, no GitHub data writes, no dispatch, no producer/quality threshold/retention changes, no worker or forecast release.
