# TacticalPulse web app (service "main", v6-C8): the whole site except Recruitment, on port 5000.
# Build from the repository root:  docker compose build main   (or: docker build -t tacticalpulse-main .)
# The image holds this service's code and the FIFA 21 dataset only; its database, the session key file and every
# secret live outside it (a named volume and the environment). .dockerignore keeps the rest out of the build.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY requirements.txt ./requirements.txt
RUN pip install -r requirements.txt

COPY shared/ ./shared/
COPY backend/ ./backend/
COPY frontend/ ./frontend/
COPY dataset/ ./dataset/
COPY run.py ./run.py

# Run as a user without root rights; the database folder (a named volume) belongs to it.
RUN groupadd --gid 10001 tfa \
    && useradd --no-log-init --uid 10001 --gid tfa --create-home tfa \
    && mkdir -p /app/data \
    && chown tfa:tfa /app/data
USER tfa

ENV TFA_DB=/app/data/football.db \
    TFA_HOST=0.0.0.0 \
    TFA_PORT=5000
VOLUME ["/app/data"]
EXPOSE 5000

# The first start builds football.db from the dataset (a minute at most), hence the long start period.
HEALTHCHECK --interval=30s --timeout=5s --start-period=180s --retries=3 \
    CMD ["python", "-c", "import urllib.request as u; u.build_opener(u.ProxyHandler({})).open('http://127.0.0.1:5000/healthz', timeout=4)"]

CMD ["python", "run.py"]
