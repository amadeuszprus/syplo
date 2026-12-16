# v0.1 preview verification

Local checks used synthetic data on Linux with Docker Compose 2.40.3 and a single app container. These measurements describe one development host.

## End to end

- Built from source on an empty named volume, created an administrator in Syplo and verified an authenticator code and created a project in Chrome. Ran the curl command copied from Setup and observed HTTP 200 and automatic confirmation. Resolved TestError and sent a fresh ID. The detail page showed two events and a regression.
- Sent real [Node, PHP and browser exceptions](sdk-setup.md). The PHP password value appeared as `[Filtered]`. Injected Debug IDs into an esbuild 0.28.2 minified bundle with sentry-cli 4.8.0 and uploaded its map via HTTP 201. Chrome reported the original `submitCart` at `../app.js:2:9` after mapping.
- Restarted the container with five events and counted five afterward. Registered a deploy with a bearer token. Resent a resolved Node error and an open PHP error. Sent a new synthetic inventory error twice with the same ID. The filtered dashboard showed one new issue with one event, one regression and one recurring issue. A subsequent online SQLite backup passed integrity checking with eight events.
- Inspected setup, list and detail screens at desktop and mobile widths from 320 to 1440 px. The README image uses a separate synthetic storefront dataset.

## Concurrent burst

On a separate fresh Compose volume, set `RATE_LIMIT=3000` to measure ingestion above the default quota. A Python requests client on loopback posted 600 uncompressed, single-frame exceptions with distinct event IDs across 20 message variants using 12 writer threads. Two additional threads fetched the authenticated, unfiltered project list 100 times in total. The server used two Gunicorn workers with four threads each and SQLite WAL.

All 600 writes and all 100 reads returned HTTP 200 in 5.87 seconds total. The 95th ordered read took 217 ms. SQLite contained 600 events and 20 issues with 30 occurrences each. No webhook or source map was active in this burst. This short run does not establish sustained capacity on a VPS.

## Automated coverage

Run `python manage.py test` as described in [Contributing](../CONTRIBUTING.md). The suite exercises project isolation, deduplication, separate authorization, deploy filtering, resolution and reopening, redaction, malformed and oversized envelopes, throttling, source maps, retention, navigation, simulated webhook failure, first-run ownership, TOTP enrollment and replay rejection, session revocation and administrator permissions. A production rollout still needs workload-specific tests, backup recovery practice and a check of the target application's SDK settings and data policy.
