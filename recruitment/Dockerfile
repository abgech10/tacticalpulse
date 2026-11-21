# TacticalPulse recruitment service (service "recruitment", v6-C8), on port 5001.
# Build from the repository root (it needs shared/):
#   docker compose build recruitment   (or: docker build -f recruitment/Dockerfile -t tacticalpulse-recruitment .)
# The image holds this service's code and the signing helper only; recruitment.db and every secret (TFA_INTERNAL_SECRET,
# DATABRICKS_TOKEN...) live outside it (a named volume and the environment). It never contains the web app.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY recruitment/requirements.txt ./requirements.txt
RUN pip install -r requirements.txt

COPY shared/ ./shared/
COPY recruitment/ ./recruitment/

# Run as a user without root rights; the database folder (a named volume) belongs to it.
RUN groupadd --gid 10001 tfa \
    && useradd --no-log-init --uid 10001 --gid tfa --create-home tfa \
    && mkdir -p /app/data \
    && chown tfa:tfa /app/data
USER tfa

ENV TFA_RECRUITMENT_DB=/app/data/recruitment.db \
    TFA_HOST=0.0.0.0 \
    TFA_PORT=5001
VOLUME ["/app/data"]
EXPOSE 5001

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import urllib.request as u; u.build_opener(u.ProxyHandler({})).open('http://127.0.0.1:5001/healthz', timeout=4)"]

CMD ["python", "-m", "recruitment"]
