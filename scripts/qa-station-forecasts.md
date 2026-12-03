# Station forecast QA archive

Each new, validated ICON-D2 or ICON-EU hourly point snapshot writes one optional
`qa-station-forecasts.json.gz` beside its point index on the existing generated
branch. There is no separate schedule, model fetch, app dependency or full-grid
archive. An extraction failure keeps the prior archive when available; the
forecast still publishes. The existing overall snapshot size cap takes priority.

The file contains original nearest-grid values at 17 named DWD SYNOP station
coordinates. Coordinates label the grid cell; values are forecasts and are
never presented as station measurements. Optional or missing values are
`null`, distinct from actual numerical zero. Snow cover is in cm; cumulative
convective/large-scale snowfall fields are water equivalent and must not be
compared directly to measured new-snow depth in cm. Use same-run, same-field
differences for accumulations, with no gaps or mixed model runs.

Each entry records the UTC model issue time `run`, pipeline file-build time
`generated`, QA extraction time `capturedAt`, SHA-256 of the point index,
grid coordinates, and positive hourly forecast leads. Valid UTC time is
`run + lead`. Neither timestamp is independent proof of when a file became
public; use deployment/push evidence to judge public availability and use
only cases issued and available before their verification period in a
prospective score. Retrospective extracts from previously published runs
are useful diagnostic cases, not newly issued forecasts.

Capacity per model: 14 days from issue time, at most 112 snapshots, at most
2 MiB compressed and 32 MiB decoded. Older entries are removed first.
Re-extracting the same run and generation retains its earliest capture.
Because input snapshot branches are rolling, this starts at future
publications and cannot reconstruct lost old forecast cycles.

Local reproduction on already downloaded tiles:
`python3 scripts/archive-point-qa.py <tile-directory>`. The existing forecast
files are not modified; this only writes the optional archive into that
directory. `python3 scripts/test-archive-point-qa.py` runs offline codec and
retention checks.
