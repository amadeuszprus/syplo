# Contributing

Use Python 3.13 and a separate environment. Start with a branch from current main.

```sh
python3.13 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
DEV=1 gunicorn syplo.wsgi --bind 127.0.0.1:8321 --reload --threads 4
```

Open the loopback address and create your first administrator in Syplo. Pair a TOTP app before accessing the dashboard.

In another activated shell run `python manage.py maintain` for webhook delivery and cleanup. Use Gunicorn for SDK tests because Django's development server cannot handle every chunked client request.

```sh
python manage.py test
python manage.py makemigrations --check
docker compose build
```

- `syplo/` contains settings, routing and WSGI startup.
- `tracker/envelopes.py` validates and reduces incoming data. `mapping.py` maps JS frames. `api.py` handles authentication, grouping, deploys and ingestion.
- `tracker/models.py` defines the SQLite schema. Include migrations for schema changes. The maintenance command lives under `tracker/management/commands/`.
- `tracker/views.py`, `templates/` and `static/` implement the dashboard.

Use synthetic data in tests, screenshots and reports. Keep raw envelopes, production DSNs, SQLite files and credentials out of commits. Document the SDK versions and the behavior you actually verified.
