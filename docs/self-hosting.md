# Self-hosting

Start with the [Quickstart](../README.md#quickstart). The Compose service runs two Gunicorn workers with four threads each and one maintenance process. SQLite uses WAL on a local Docker volume named `syplo-data` in the Compose project. Run one container per database. Keep the volume on local storage.

## Accounts and recovery

On an empty database, the first valid account submission creates the administrator. Keep the instance private until you finish enrollment. On a VPS, start Compose with its defaults and run `ssh -L 8321:127.0.0.1:8321 user@your-server` from your workstation. Open the local URL in the [Quickstart](../README.md#quickstart). The first-run form closes as soon as the account exists.

Each sign-in requires a password and a six-digit TOTP from an authenticator app. Accounts created before this update must sign in again and pair an app. Scan the QR code or enter the private key in a time-based account. Codes change every 30 seconds. After a successful verification, wait for a new code before signing in again. Keep your phone and server clocks synchronized. If the five-minute verification window closes, sign in again. A new enrollment attempt creates a new QR code.

- Under **Settings → Account**, change your password or replace your authenticator. The old device remains valid until you verify its replacement.
- Administrators use **Settings → Team** to create accounts, assign roles, disable access, set passwords and reset another user's authenticator. Verify identity before resetting access. A reset invalidates existing sessions and requires enrollment on the next sign-in.
- If the sole administrator loses the device, a trusted server operator can run `docker compose exec syplo python manage.py reset_authenticator USERNAME` and confirm the username. Restrict access during recovery. If password compromise is suspected, first reset the password with `docker compose exec syplo python manage.py changepassword USERNAME`.
- SQLite stores TOTP secrets, CI tokens and webhook URLs. Restrict access to the data volume and encrypt backups. Neither deploy registration nor SDK ingestion requires an interactive session.

## VPS setup

Copy these settings to a private `.env` file next to `compose.yaml`, replacing the example hostname. Run `docker compose up --build -d` after changes.

```dotenv
ALLOWED_HOSTS=errors.example.org
PUBLIC_URL=https://errors.example.org
SYPLO_PORT=8321
RATE_LIMIT=120
RETENTION_DAYS=30
```

- Compose binds to `127.0.0.1:8321` by default. Put a TLS reverse proxy on the same host and forward requests to that address. Preserve Host, paths, query strings, Authorization, X-Sentry-Auth and Content-Encoding. Serve Syplo at the origin root. Redirect HTTP to HTTPS at the proxy.
- `ALLOWED_HOSTS` takes comma-separated hostnames without schemes, ports or spaces. It defaults to `localhost,127.0.0.1`. Set `PUBLIC_URL` to the external origin including scheme and any nonstandard port. HTTPS enables secure session and CSRF cookies. With a blank value the setup page derives its URL from the request.
- The DSN is public. Anyone holding it can submit synthetic errors or consume quota. Limit abusive traffic and login attempts at the proxy. Use separate request size limits for envelopes and maps. Avoid logging request bodies and sensitive headers.
- `RATE_LIMIT` is the maximum authenticated envelope requests per project per UTC minute. Invalid bodies, sessions and retries consume quota. A 429 includes Retry-After. Envelopes are limited to 1 MiB both before and after decompression.
- All authenticated users can inspect and change issue status in every project. Only trust administrators with project secrets and user access. Protect the database, backups, CI token and webhook URL as secrets.
- The persistent `/data` directory holds `syplo.sqlite3`, SQLite sidecars and a generated Django signing secret. Outside Compose, `DATA_DIR` defaults to the local `data/` directory.

## Event data and retention

The stored event fields are project, event ID, issue and optional deploy references, UTC receipt time, release, classification, user ID and up to 50 frames (filename without URL query or fragment, function, line, column, module, in-app flag and up to five lines of code before and after the line for the first 20 frames). Each event also keeps up to four chained exceptions with their frames, handled or unhandled mechanism, level, transaction, platform, server name, SDK name and version, up to 30 tags, browser and operating system read from the User-Agent header, device and runtime from SDK contexts, request method and URL, and the last 50 breadcrumbs (time, type, category, level, message and only method, URL, status code, from, to and reason from their data). Issue records store project, environment, SHA-256 grouping digest, exception type, masked message, latest release, count, first and last receipt times and resolution state. Missing environment and release default to `production` and `unknown`. Limits are 100 characters for environment, 200 for release, 160 for type and function, 2,000 for message and 500 for filename.

Syplo drops raw envelopes, user email, name and IP address, request headers including the User-Agent string itself, cookies, request bodies, extra data, frame variables and attachments. It masks common credentials including named passwords and tokens, Basic and Bearer values, URL credentials and recognizable JWTs. Free text, URLs, breadcrumbs, code lines and file paths may still contain personal or sensitive data. Filter data in the SDK before transmission. Source map records keep the project, Debug ID, update time, v3 mappings, source paths and names. Source text is discarded.

Every hour the maintenance process removes events older than `RETENTION_DAYS`, inactive issues past that cutoff, old deploys without retained events and old maps. Re-upload maps for long-lived releases. Active issues preserve lifetime counts and first seen times. An expired issue can appear as new again. Expired IDs lose deduplication. Retention does not erase backups or guarantee physical erasure of SQLite pages.

## Backup and restore

Run from the Compose directory. This Linux example makes an online SQLite backup and copies the signing secret. Use a new directory each time. Encrypt backups and move them off the host.

```sh
umask 077
backup="$HOME/syplo-$(date +%Y%m%d-%H%M%S)"
mkdir "$backup"
docker compose exec -T syplo python - <<'PY'
import sqlite3
with sqlite3.connect('/data/syplo.sqlite3') as src, sqlite3.connect('/tmp/syplo.backup') as dst:
    src.backup(dst)
    assert dst.execute('PRAGMA integrity_check').fetchone() == ('ok',)
PY
docker compose cp syplo:/tmp/syplo.backup "$backup/syplo.sqlite3"
docker compose exec -T syplo cat /data/secret > "$backup/secret"
docker compose exec -T syplo rm /tmp/syplo.backup
```

Restore into a **fresh Compose project** using the same code revision. Set `backup` to your chosen directory and ensure the new project name is unused. Stop the old service before switching traffic. Keep the original volume until you have verified login and event counts. Restored pending webhooks may be sent again.

```sh
docker compose stop
export COMPOSE_PROJECT_NAME=syplo-restored
docker compose build
docker compose run --rm --no-deps -T syplo sh -c 'umask 077 && test ! -e /data/syplo.sqlite3 && cat > /data/syplo.sqlite3' < "$backup/syplo.sqlite3"
docker compose run --rm --no-deps -T syplo sh -c 'umask 077 && test ! -e /data/secret && cat > /data/secret' < "$backup/secret"
docker compose up -d
```

Keep using that Compose project name after the switch. For a rehearsal use an isolated host, a different port and restricted outbound access. Never copy a live SQLite database file on its own or run `docker compose down -v` on a volume you need.

## Update and diagnose

Back up first. Check out the reviewed main commit, run `docker compose up --build -d` and inspect `docker compose logs --tail 100`. Startup runs migrations. For rollback restore a matching backup with the previous code.

If no event appears, clear filters and run the test command on **Setup**. Confirm that the SDK can reach the displayed hostname. Check the browser network tab, CSP, proxy logs, SDK flush on short-lived processes and available disk space. HTTP 400 suggests a malformed envelope or unsupported encoding, 403 a key or token mismatch, 413 a size limit and 429 a full minute quota. A 200 with an empty object usually means the SDK sent a session or another unsupported item. For missing deploys compare both labels and check the registration time. For missing alerts inspect container logs and the receiver's HTTP status.
