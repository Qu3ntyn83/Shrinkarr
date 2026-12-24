FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DATA_DIR=/data TZ=Europe/Berlin
RUN apt-get update && apt-get install -y --no-install-recommends tzdata && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/shrinkarr
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app

ARG PUID=1000
ARG PGID=1000
RUN (getent group ${PGID} >/dev/null || groupadd -g ${PGID} shrinkarr) \
    && (getent passwd ${PUID} >/dev/null || useradd -u ${PUID} -g ${PGID} -M -d /data -s /usr/sbin/nologin shrinkarr) \
    && mkdir -p /data && chown ${PUID}:${PGID} /data
USER ${PUID}:${PGID}

EXPOSE 8586
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8586/api/health')" || exit 1
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8586", "--proxy-headers"]
