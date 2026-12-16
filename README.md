<picture>
  <source media="(prefers-color-scheme: dark)" srcset="static/brand/logo-dark.svg">
  <img src="static/brand/logo.svg" alt="Syplo" width="172">
</picture>

# Self-hosted error tracking

See what broke after deploy. Choose a release to find new exceptions and issues that came back after you resolved them. Open an issue to see its stack trace, environment, release and recent occurrences.

**v0.1 preview** · One container, SQLite on a persistent volume, Django and the [MIT license](LICENSE). Build from source. No published image yet.

![Syplo showing new issues and regressions for a synthetic storefront deploy](docs/dashboard.png)

## Quickstart

Install Docker with Compose v2 and Git. From a terminal on the Docker host, run

```sh
git clone https://github.com/amadeuszprus/syplo.git
cd syplo
docker compose up --build
```

Once Gunicorn starts, open another terminal in the same directory. Choose your own username and password at the prompts.

```sh
docker compose exec syplo python manage.py createsuperuser
```

1. Sign in at [127.0.0.1:8321](http://127.0.0.1:8321/). Enter a project name and select **Create project**.
2. On **Setup**, copy the test command and run it on the host with curl and OpenSSL. It sends a synthetic `TestError` to your own project using its public key.
3. Look for HTTP 200 and **First event received**. Open **View issues** and click **TestError**. Resolve it, then run the command again to see a regression in the event history.
4. Copy the DSN into your SDK. For remote clients, configure [HTTPS and your public origin](docs/self-hosting.md) first.

For background operation use `docker compose up --build -d`. Keep the data volume when restarting or updating.

## Guides

- [Connect JavaScript and PHP, upload source maps and check SDK versions](docs/sdk-setup.md)
- [Register a deploy from CI, classify issues and deliver webhook alerts](docs/deploys.md)
- [Host on a VPS, review stored fields, back up SQLite and troubleshoot](docs/self-hosting.md)
- [Read the verification notes and local burst results](docs/verification.md)
- [Run locally and contribute](CONTRIBUTING.md)
- [Download the logo, favicon and GitHub card](docs/brand.md)

Syplo accepts exception events from a subset of the Sentry envelope protocol. All signed-in users share project access. Tracing, profiling, replay, fine-grained roles and billing are outside this preview.
