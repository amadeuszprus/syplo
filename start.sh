#!/bin/bash
set -eu
umask 077
python manage.py migrate --noinput
python manage.py maintain &
jobs_pid=$!
gunicorn syplo.wsgi --bind 0.0.0.0:8000 --workers 2 --threads 4 &
web_pid=$!
trap 'kill -TERM "$jobs_pid" "$web_pid" 2>/dev/null || true; wait' EXIT
trap 'exit 0' TERM INT
wait -n
exit 1
