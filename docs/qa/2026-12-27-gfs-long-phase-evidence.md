# WetterNah P0 — source/production evidence for retained long-range GFS phase fields
**Audit date:** 27 December 2026, approximately 17:32–17:40 UTC. Read-only data/source/browser verification. No source, code or production configuration changes made during this audit.

## Exact production data and frontend

- NOAA GFS cycle 2026-12-27 12 UTC, generated 17:02:52.673339 UTC, automatic native global publication 17:25:43 UTC, immutable snapshot [cd4eb19ee40287d064ac868730a20e6021ffdbb3](https://github.com/colinheinz07-spec/Wetter-App/commit/cd4eb19ee40287d064ac868730a20e6021ffdbb3).
- [Exact point manifest](https://raw.githubusercontent.com/colinheinz07-spec/Wetter-App/cd4eb19ee40287d064ac868730a20e6021ffdbb3/point-index.json) schema 3: Europe bounds −25…42°E,34…71°N; 269×149, 0.25°, six-hour leads 0…240 h, tile size24. `profileHorizonHours:36` still limits the *full* expert profile; the 15 retained low-level original T/RH/HGT keys at 975/950/925/900/850 hPa are present through +240.
- Exact [point-5-2.json.gz](https://raw.githubusercontent.com/colinheinz07-spec/Wetter-App/cd4eb19ee40287d064ac868730a20e6021ffdbb3/point-5-2.json.gz) SHA256 `97e5765e25aa86048796f6ff678dddd84716168d4fdcf404e0cd5bfc9cbe44c0`; manifest/packet run, generated, key and length validated by exact production frontend functions.
- [Live asset](https://wetter-warning-preview.colinheinz07-f9f.workers.dev/assets/app.js) fetched directly and matched SHA256 `4f23b61f45cf651c4d6f8da5d931463d2ca4772b7e0d50e652980e47f5550597` of authorized mobile main dc8974c69817ef934d973a13ddc077b37d7bc0b1. Executed exact published `validatePointManifest`, `pointCell`, `pointDataset`, `realModelValue`, `frameVal`, `forecastPhaseThermodynamics`, `frameWeather` and dependencies in an isolated Node VM with actual tile. No edits to these functions. `pointDataset` consumes all validated frame keys; no 36h gate in phase fallback.

## Original model source comparison

NOMADS small-subset request returned HTTP403 in the audit environment; stopped that path. The independently available official NOAA open-data S3 GFS archive provided exact 0.25° original GRIB messages:
- https://noaa-gfs-bdp-pds.s3.amazonaws.com/gfs.20261227/12/atmos/gfs.t12z.pgrb2.0p25.f186 ; index SHA256 `a773f7c8d342ad8fcfb4de557da09711b9ad79bea3e1c592de9e01bc7bb47c27`
- https://noaa-gfs-bdp-pds.s3.amazonaws.com/gfs.20261227/12/atmos/gfs.t12z.pgrb2.0p25.f222 ; index SHA256 `0c097431890a7475acd4b783322a61f38b44010ad2ed3104370dede6977d5f1b`.

33 selected byte ranges: exact HTTP206 Content-Range, exact byte length, GRIB/7777 markers and SHA256 verified; ecCodes decoded each original message. Checked dataDate 20261227, dataTime1200, endStep186/222, regular_ll, dx=dy=0.25°, no alternate-row layout. Extracted exact grid-point coordinates, not interpolation. 24 directly comparable physical fields matched the pack within half its declared quantization; raw accumulated interval compared with adjacent rounded totals within 0.1mm combined quantization. No values assigned from surface-temperature-only inference.

### Profile-dependent case 8.00°E, 51.25°N, +186h (4 Jan 2027 06 UTC / 07 MEZ)

| Pressure (hPa) | Original T (°C, rounded here) | Packed T °C | Original RH % | Packed RH % | Original geopotential height m | Packed height dam |
|---:|---:|---:|---:|---:|---:|---:|
|975|−1.22814|−1.2|98.2|98.2|329.34328|32.9|
|950|−0.27443|−0.3|95.2|95.2|537.00601|53.7|
|925|−1.08760|−1.1|85.0|85.0|750.17562|75.0|
|900|−2.79760|−2.8|83.6|83.6|968.11778|96.8|
|850|−6.58783|−6.6|84.6|84.6|1417.88900|141.8|

- Original orog395.25938m, packed395m. 975hPa height329.34328m is below model terrain and explicitly excluded; accepted pressure levels are +142,+355,+573,+1023m AGL, contiguous and cold. No below-ground extrapolation.
- Original T2m271.09041K = −2.05959°C, packed−2.1°C; RH98.6% exactly; ps96694.825Pa→966.94825hPa, packed966.9hPa; snow water stock4.224mm→4.2mm (not new snowfall); wet bulb calculated from packed 2m variables ≈−2.36°C.
- All four *instantaneous* categorical originals (CRAIN, CSNOW, CFRZR, CICEP) are zero; packed ptype0 represents a dry end-of-interval, not a phase for previous precipitation.
- Original APCP180–186 =0.1875mm, packed cumulative difference0.2mm (rate ≈0.0333mm/h). Positive amount despite dry endpoint. Actual published asset classifies `20_schnee_1`, "Leichter Schneefall", phase snow, estimatedPhase true, source GFS · Feuchttemperatur und durchgehend kalte untere Luftschicht. Counterfactual removing just the 15 low-level phase keys from that frame yields `69_niederschlag_unbestimmt`, "Phasendaten fehlen", phaseUnavailable true. This is a genuine profile-dependent fallback, not proof weather will occur.

### Near-Freilingen audit cell 8.00°E, 50.50°N, +222h (5 Jan 18 UTC) and +228h (6 Jan 00 UTC)

**Coordinate clarification (18:34 UTC):** the audit query used approximate 7.9°E/50.6°N. The deployed location catalogue (`assets/basemap.js`, authorized mobile source dc8974c69817ef934d973a13ddc077b37d7bc0b1) defines Freilingen as 7.8347°E/50.5592°N; its actual nearest native 0.25° cell is 7.75°E/50.50°N. Thus the original GRIB and frontend comparisons below prove the nearby 8°E grid cell, not the exact app-selected Freilingen cell. The independent +186 8°E/51.25°N thermodynamic fallback test is unaffected.

- +222 original T2m273.77381K = +0.62381°C packed+0.6°C; original 975hPa +0.48553°C→+0.5°C, 950hPa−0.66348°C→−0.7°C; WEASD3.872mm→3.9mm. Raw categorical CSNOW=1, CRAIN/CFRZR/CICEP=0, packed ptype5. Actual asset returns "Leichter Schneefall", explicit GFS phase, not thermodynamic fallback. Packed cumulative difference5.0mm/6h.
- +228 published tile alone (NOAA original not independently decoded here) T2m+1.1°C, ptype1 (rain endpoint), above-terrain 950/925/900/850 temperatures+1.0/+0.6/+1.0/+2.8°C; asset returns "Mäßiger Regen", explicit GFS phase. Packed 7.3mm/6h and SWE stock rises 3.9→8.8mm, so do **not** infer the whole interval was liquid or convert SWE stock to snowfall. This test establishes discrete native model phase and correct use, not interval phase history.

## Actual browser, distinct from single-source frame replay

Live browser at 18:40 MEZ, selected supported municipality Finnentrop (Olpe, NRW), expanded 4 Jan 2027: daily "Leichter Schneefall", total 0–0.5mm (~0.3mm). Vormittag 06–12 MEZ −1°C, "Leichter Schneefall", 0–0.5mm (~0.05mm), 0–0.5cm new snow. Expanded "Quellen und Details" explicitly showed phase source **IFS-Niederschlagsart**, actual temperature IFS run 27 Dec 01:00 MEZ. It is an aggregate local forecast; NOT evidence that GFS dominates or that Finnentrop's blend is identical to the exact GFS audit cell/frame. Initial Freilingen browser displayed different long-range IFS/AIFS-selected day summaries, also not a GFS-only comparison. These observations establish UI rendering and source separation only.

## Independent natural warning cycle

Regional ICON-D2 15 UTC exact snapshot `3ca60ee2d7889b31c549d5057d517aa2dee99787`, generated17:02:51.886697Z, 49 leads / 5044 fields, 646×476 grid step0.02°. Subsequent automatic mobile warning snapshot `99d54e3c3cbff8cd3b47fc7ac304b13f619ffac4`, generated17:31:45Z, national-risks.json.gz SHA256 `eec108ec48cab0f36843b3bc4c954cc894fc1e477139272786c64b297c66880f`, explicitly listed ICON-D2 run epoch1798383600 (15Z) sourceProduct icon-d2-de, ICON-EU12Z, IFS-short06Z, regional GFS06Z. Native global GFS12Z is not equivalent to regional warning GFS12Z. No manual triggers.

## Source message reproducibility (no raw large files retained in repository)

| Lead h | Parameter | Level | GRIB step | Byte range inclusive | SHA256 |
|---:|---|---|---|---|---|
| 186 | HGT | 850 mb | 186 hour fcst | 336456349–337341458 | `745bbdf3310df2baacf1d12cf5d54e012f3b5461ca75bc436c22d6352ff536c6` |
| 186 | TMP | 850 mb | 186 hour fcst | 337341459–338174725 | `5a4591ed2f000f03ea6d898877465f55f51a51ce29a4cff2fa75a7dbe5c7575c` |
| 186 | RH | 850 mb | 186 hour fcst | 338174726–339037092 | `f7390276868cfb2d13154e91bd2ecc134183c22a08839face6cea4284c029955` |
| 186 | HGT | 900 mb | 186 hour fcst | 348293337–349201574 | `97fc052895bb38f28dc94c476b54528b319611f136c1ec81d3633597c559813e` |
| 186 | TMP | 900 mb | 186 hour fcst | 349201575–350047342 | `13cd3c3da97b886b14646dbf7610cdf3ed0e2948365de24545f9a6561b5ae9d0` |
| 186 | RH | 900 mb | 186 hour fcst | 350047343–350908840 | `d4c9d7dba5f8a0592c1209a4b87d3900c2477ed0620321a822414f5a9b737749` |
| 186 | HGT | 925 mb | 186 hour fcst | 360357679–361277872 | `dcdba9645751a7b24a91b6f49af44780265f4e5fb890eb7997967357597589a5` |
| 186 | TMP | 925 mb | 186 hour fcst | 361277873–362124031 | `938c58f9f5bc52f4e38e36e746a983171fc92f4c1722641d9a6ba534beb5258b` |
| 186 | RH | 925 mb | 186 hour fcst | 362124032–362977432 | `5691d246f98d53062f50ecf7830e1799d7ebcb1cb9b40c45c8da3cb8e648374d` |
| 186 | HGT | 950 mb | 186 hour fcst | 372176031–373113537 | `9e1714b78a6f0f606eb8034df62f0144a1fca12318154f79bd9616cf7aa4b40b` |
| 186 | TMP | 950 mb | 186 hour fcst | 373113538–373953103 | `55661beb724a375ab191e328118245a8eb84b1aac5e7da3733afd4e7220446cc` |
| 186 | RH | 950 mb | 186 hour fcst | 373953104–374789862 | `d510bb5313d67686d64334cc1e5452141705176a5757e0afc5b2b02d8c0655f5` |
| 186 | HGT | 975 mb | 186 hour fcst | 383883431–384837935 | `36a050c9f7aba9267c1d594877de1145bf10d4fdf646befe6cd26784b043285f` |
| 186 | TMP | 975 mb | 186 hour fcst | 384837936–385673949 | `d3dd58b13dbf277505846dbf4fc6a0bdd64578929a10e32fd8374412abbd6feb` |
| 186 | RH | 975 mb | 186 hour fcst | 385673950–386487571 | `a2a4d12dbda52a740bb8bb66c0f84905ac521c03b4482a6bf750511683fa6c91` |
| 186 | PRES | surface | 186 hour fcst | 407111501–407942489 | `947e367f4f2f6807bd5ea5b81633fbd3f427f7e2ee46b3668f0ec608492db3a9` |
| 186 | HGT | surface | 186 hour fcst | 407942490–408434932 | `a4b5b44b9c751504e2d66b62811aea2391c066a023d589a0459bdb10e6246395` |
| 186 | WEASD | surface | 186 hour fcst | 414309147–414889673 | `3f43ca9e8d50ff07cfc31e9665f211bb437e8e5ae0a0f2c76f87293c6754b683` |
| 186 | TMP | 2 m above ground | 186 hour fcst | 416063620–416566467 | `2afc042ebc46846fc239f79b12872221ccbfd7d71caea1282fc628e883d43d82` |
| 186 | RH | 2 m above ground | 186 hour fcst | 418666766–419447333 | `1f837fefd75e91ffeb5230b80a71667f5c3e8aec63062e1a1b40e3f78efc63f1` |
| 186 | APCP | surface | 180-186 hour acc fcst | 426303779–426655562 | `15b75239f2371412412d536640a48b06fb75e64512725733a5ded9ee07a78158` |
| 186 | CSNOW | surface | 186 hour fcst | 428598653–428636623 | `aa4a65ca7ae8e1c54510dab5b6f271b22cb850fd8ce4140f7ddcee28382c0124` |
| 186 | CICEP | surface | 186 hour fcst | 428636624–428636853 | `4a77fedf0ce590244163dd4bd6f761e6b64789b4cd50faad44c98394211cbe73` |
| 186 | CFRZR | surface | 186 hour fcst | 428636854–428637482 | `f0037642025693196d32dc32f8e4b0b4ac173434712d043fed44fba965051dc2` |
| 186 | CRAIN | surface | 186 hour fcst | 428637483–428741921 | `cc370bcd0b5d76b33aba9ac18059c2122913dc117c41e2b5ceda1a2bcec87b88` |
| 222 | TMP | 950 mb | 222 hour fcst | 372471192–373320172 | `46b6cc16d31a55bcc660036c27e2bbbfd4d7ad6b5e8026450e5f337d7fb160c4` |
| 222 | TMP | 975 mb | 222 hour fcst | 384203319–385048299 | `672d8553c9195160d25fcb99036212a20010755cead3063db10bdfc87b21a079` |
| 222 | WEASD | surface | 222 hour fcst | 413942130–414481739 | `aed08fbcb5cc8ffaba002424a244c102e480e3c0b19085260c6756ad0de3f149` |
| 222 | TMP | 2 m above ground | 222 hour fcst | 415600746–416475641 | `2cb55d185e9af7814d807dc0dd50aa598f39b4c9e54e467857906c32d1b52e39` |
| 222 | CSNOW | surface | 222 hour fcst | 429156680–429195757 | `84c01974532a219a8ff0a08de485c8f681122faf82af833ca93be62bee690141` |
| 222 | CICEP | surface | 222 hour fcst | 429195758–429196104 | `599d7efed49b6b721239300471c2f7726fc1f59f5e94ec9128650f5718e14709` |
| 222 | CFRZR | surface | 222 hour fcst | 429196105–429196819 | `d5a603f8ec61835dd8e3085fe04cdda02a8bea262c73c14c6cc105300618489f` |
| 222 | CRAIN | surface | 222 hour fcst | 429196820–429299173 | `d83b9abd6c3ec66b5f4a2373f09b14c4085ad7c3f535a1ab8c7fa959166faeed` |

**Limitations:** two selected real GFS grid cells/forecast times independently decoded, one exact phase-fallback counterfactual, one explicit positive-temperature snow control and one packed-only rain endpoint. No observation of future weather and no nationwide or all-model phase acceptance. No claim that this alone establishes 48h/7-day stability. No change of warning matrix, public app, imports, cadence or costs.
