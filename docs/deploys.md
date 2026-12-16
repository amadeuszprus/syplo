# Deploys and alerts

Open **Admin → Projects**, select the project and copy **Token** to a masked CI secret named `SYPLO_TOKEN`. This credential grants deploy registration and source map uploads for one project. Rotate it by replacing the field with the output of `openssl rand -hex 32` and updating CI. The public DSN and a dashboard session do not grant CI access.

## Register a release

Set the base URL and numeric project ID (the last part of the DSN). Run this once per rollout, before the new build starts reporting exceptions. Supply the same case-sensitive release and environment to the SDK.

```sh
export SYPLO_URL=https://errors.example.org
export PROJECT_ID=1
curl -fsS "$SYPLO_URL/api/$PROJECT_ID/deploys/" \
  -H "Authorization: Bearer $SYPLO_TOKEN" \
  -H 'Content-Type: application/json' \
  --data '{"release":"v2.4.0","environment":"production"}'
```

HTTP 201 returns an `id`. Select the matching deployment in **Issues → Deploy → Apply** or visit `/projects/1/?deploy=ID` using your project and deploy IDs. Each call creates a new record. Syplo assigns an incoming event to the latest already registered deploy matching project, environment and release. Earlier events keep their original assignment. Times are UTC server receipt times, including delayed uploads. Use unique build identifiers whenever possible.

## How to read the list

Within a project and environment, Syplo groups by exception type, masked message, innermost filename and function. Line, column and release can change without splitting the group. Variable message text, different bundle paths or missing maps may split one bug into separate groups.

- **New** means the first observation of this issue occurred in the selected deploy.
- **Regressions** shows an occurrence that arrived while the issue was resolved. Syplo reopens it automatically. Manual reopening by itself creates no regression.
- **Recurring** covers issues already open when they occurred again.

If both new and regression events exist for one issue in a deploy, regression takes precedence. Classification uses retained events. Status always reflects the current issue. Within a deploy, the event count and last seen time cover that deploy. The 14-day chart spans releases. Group sizes are per page. The detail page shows lifetime counts, the latest stack and up to 50 recent events across releases.

## Webhook

Set **Webhook** on the project in Django Admin to a trusted HTTPS receiver. Leave it empty to disable delivery. A new issue or regression queues a JSON POST even if CI has not registered a deploy. Repeats only update the issue and event history.

```json
{
  "project": "Storefront",
  "issue_id": 42,
  "event_id": "0123456789abcdef0123456789abcdef",
  "classification": "regression",
  "kind": "TypeError",
  "environment": "production",
  "release": "v2.4.0"
}
```

The container runs a separate process that reads pending alerts from SQLite. Return a 2xx response. Failures are logged and retried after roughly 30, 60, 120 and 240 seconds. After five failed attempts the alert is dropped. Delivery can repeat after a crash. Deduplicate by project and event ID. Payloads are unsigned and contain untrusted strings. Protect the receiver and restrict access to project administration. Changing the URL also redirects pending notifications to the new destination.
