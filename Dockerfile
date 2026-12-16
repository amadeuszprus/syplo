FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATA_DIR=/data
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --uid 10001 --create-home syplo && mkdir /data && chown syplo /data
COPY manage.py start.sh ./
COPY syplo syplo
COPY tracker tracker
COPY templates templates
COPY static static
RUN DATA_DIR=/tmp/build python manage.py collectstatic --noinput && rm -r /tmp/build
USER syplo
EXPOSE 8000
CMD ["bash","start.sh"]
