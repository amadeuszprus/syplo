# Connect an SDK

Create a project, open **Setup** and copy the DSN. It looks like `https://PUBLIC_KEY@errors.example.org/1`. The final number identifies the project. Anyone with this DSN can send events. Keep the CI token out of the SDK.

For an existing integration, replace the DSN. To use the deploy filter, send the same release and environment you [register in CI](deploys.md). For a cross-origin browser app, allow the Syplo origin in your CSP `connect-src`. A DSN pointing to localhost works only for clients on that host.

## Tested clients

| Client | Version | Observed |
| --- | --- | --- |
| @sentry/browser | 11.27.0 | Chrome exception, cross-origin request, minified stack with Debug ID |
| @sentry/node | 11.27.0 | Node exception, chunked request, stack and regression |
| sentry/sentry | 5.0.0 | PHP exception, header authentication and masked message |

### Browser

Install `@sentry/browser` with npm. In the application entry point, replace the sample DSN.

```js
import * as Sentry from '@sentry/browser'

Sentry.init({
  dsn: 'https://PUBLIC_KEY@errors.example.org/1',
  release: 'v2.4.0',
  environment: 'production'
})
Sentry.captureException(new Error('Shipping zone unavailable'))
```

### Node

Install `@sentry/node`, set `SENTRY_DSN` and run this as an ES module.

```js
import * as Sentry from '@sentry/node'

Sentry.init({ dsn: process.env.SENTRY_DSN, release: 'v2.4.0', environment: 'production' })
Sentry.captureException(new TypeError('Price unavailable'))
await Sentry.close(3000)
```

### PHP

Run `composer require sentry/sentry` and set `SENTRY_DSN` in the PHP process environment.

```php
<?php
require 'vendor/autoload.php';
Sentry\init([
    'dsn' => getenv('SENTRY_DSN'),
    'release' => 'v2.4.0',
    'environment' => 'production',
]);
try {
    throw new RuntimeException('Catalog sync failed');
} catch (Throwable $e) {
    Sentry\captureException($e);
}
```

## Wire format

Syplo implements an exception subset of the [Sentry envelope format](https://develop.sentry.dev/sdk/foundations/envelopes/). Send `POST /api/{project_id}/envelope/` with the public key in `sentry_key`, Sentry auth headers or an envelope header DSN. The endpoint accepts plain, gzip and zlib-wrapped deflate bodies. It reads newline-delimited items and explicit byte lengths. The ceiling is 64 items and one exception event per envelope.

An `event` item must include `exception.values` or an exception array. Syplo uses the final exception and its stack, falling back to the event stack. It ignores other items, attachments, message-only events and sessions. HTTP 200 with an `id` means an exception was accepted or deduplicated. An empty object means nothing was stored. Event IDs are 32 hexadecimal characters from the event or envelope. If omitted Syplo generates one. Repeated IDs within a project are ignored while the event is retained.

## Source maps from CI

Build JavaScript with external v3 source maps. After minification and before publishing the artifacts, inject Debug IDs. The tested tool was `sentry-cli` 4.8.0 via the npm package `@sentry/cli`. Only local injection was tested. Syplo has its own HTTP upload endpoint and does not implement Sentry artifact bundle uploads.

Set the variables described in [Deploys](deploys.md). For one bundle and its matching map, run

```sh
npx sentry-cli sourcemaps inject dist
curl -fsS "$SYPLO_URL/api/$PROJECT_ID/maps/" \
  -H "Authorization: Bearer $SYPLO_TOKEN" \
  -H 'Content-Type: application/json' \
  --data-binary @dist/app.js.map
```

Repeat the curl step for each map. Check that the returned UUID matches `debug_id` or `debugId` in the file. Serve the injected JS bytes and keep maps private. Trigger a **new event** through the browser SDK. Open the latest stack in Syplo and verify the original file and line. Mapping runs at ingestion and uses the SDK's `debug_meta.images` code file and Debug ID within the project. Uploading again replaces the map for future events.

The preview supports flat v3 maps up to 8 MiB with at most 150,000 mapping separators, 48 characters per segment and four matching maps per event. It uses paths from `sources` directly and ignores `sourceRoot` and source contents. Frames without matching metadata or line and column numbers keep their generated positions.
