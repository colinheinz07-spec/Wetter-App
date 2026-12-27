# Actual active weather-pipeline updater – read-only parity investigation (27 Dec 2026)

This is the distinct existing `wetter-live-updater`, NOT `wetter-model-hourly` and not the Live-App serving Worker. Existing authorized Cloudflare management session, read-only. No settings/secret values read or changed; no deployment, scheduled event, manual workflow dispatch, cadence or account change.

## Direct active source evidence

The actual production dashboard and Deployments view independently agreed: active version shown **0f936acc**, 100% Ready, manually deployed from Dashboard on **07 Dec 2026 21:31:38 UTC**. The editor displayed the same version prefix as “Active / Latest”. Full UUID not exposed by the UI (copy control returned empty), so report the verified displayed prefix, not an invented full ID. One existing trigger and one existing D1 recovery binding, logs enabled. Ordinary read-only preview health response confirmed `*/5 * * * *` and observed workflow_dispatch starts at 27Dec20:45:47Z for the four existing workflows. Health explicitly says successful dispatch is not fresh publication.

The active editor's existing file `wetter-live-updater.js` was selected/copied without changing a character; Deploy remained disabled. UTF-8 LF text, **22,110 bytes**, SHA256 computed from that exact selected text:
```
964b97344571072c7f40bdc49c0d9030b0f39d00f43e06e01f7c7843da5e05e8
```
This is the hash of editor text, not an independently downloaded platform deployment binary. The actual editor source contained these directly observed public-safe relevant lines (not full source dump):

```js
await github(token, `${encodeURIComponent(name)}/dispatches`, {
...
    body: JSON.stringify({ ref: "main" })
...
const summary = { at: new Date(now).toISOString(), successes, errors };
console.log("weather-pipeline-tick", JSON.stringify(summary));
...
await executeTick(env, now, controller?.scheduledTime ?? now);
```

Actual active updater therefore confirms legacy lack of propagated slot ID in the existing weather workflow POST payload and lack of scheduled slot/run association in tick summary. This is not merely inferred from current modular repo code. Do not equate exact five-minute-looking run creation times with accepted exact cycle correlation. The independent historical adapter remains conservative. Preview was read-only; editor exited unchanged.

## Repo parity status

Current Mobile main guard857056f45ea6ac94daef387ce3120a67c44bad76 contains modular `cloudflare/wetter-live-updater.mjs` (11,524 bytes, Git blob7158d4969412938489a8dc7246a1c4015b0301c0), newer independent native recovery logic. The active 22KB editor source is a bundle (esbuild-style name helper and embedded `model-freshness.mjs`); comparing module SHA directly to bundled editor SHA is invalid.

Bounded read-only historical path queries as of manual deployment gave latest changes to live updater and model-freshness both at **8d63059311f73481b0fb98b1174b8ffa4943d399**, 06Dec22:31:46Z, message "Guard recovery with verified quota and recheck late scheduled runs". Candidate exact repo Git blobs:
- updater 3630090ccc1548868c5c0f3c25257038473ce2cc (8,457 bytes)
- model-freshness 025d7d1477b22178d247b73d743e0fc29e1decaa (12,105 bytes)
- recovery-lock 0bf0499d1121c244ddca7c5a698295d69d32a345 (748 bytes; last changed726acc3…).
- candidate config `cloudflare/wrangler.jsonc` Git blob0e9171530d49b2b43093c9a17b20bdb2e49e70f3, name wetter-live-updater, main wetter-live-updater.mjs, compatibility_date2026-11-23, same 5min cron, recovery false, observability true. This is repository config, not assertion about live runtime flags/bindings.

Candidate source has matching visible dispatch/summary/scheduledTime statements and is compatible in approximate bundle size; **not exact source parity**. Exact historical tree had no pinned updater bundle or wrangler/esbuild package/lock root; current tree only has a separate model-hourly bundle/build and model-hourly production baseline. Manual active deployment metadata does not identify a source commit/build-tool version or exact bundler options, and environment has neither preinstalled wrangler nor esbuild. No arbitrary current tool install or guessed rebuild treated as proof; matching markers alone are insufficient. Thus exact reproducible bundle/source/runtime parity remains **open**. Candidate historical commit is a possible source to investigate after review, not a basis for rebuilding/redeploying current active Worker.

No further browser retries/activation. Existing optional workflow context and pure adapter drafts stay isolated. Before any corresponding payload patch, establish exact authorized source/bundle reproduction (or explicitly review a new minimal candidate against active extracted version via approved reproducible procedure); deploy nothing merely because prefix/source snippets look similar.
