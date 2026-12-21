# One image for all Python services (ingest-api, dq-worker, signoff, trainer, dashboard);
# the command selects the service.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    OMP_NUM_THREADS=1 \
    OPENBLAS_NUM_THREADS=1 \
    DETECTOR_CONFIG=/app/formats/detector.yaml \
    MPLCONFIGDIR=/tmp/matplotlib

WORKDIR /app
COPY pyproject.toml ./
COPY formats ./formats
COPY data_fetch ./data_fetch
COPY services ./services
RUN pip install ".[rucio,plots]"

# /models must exist and belong to the service user: a fresh named volume copies this ownership.
RUN useradd --uid 1000 --create-home tier0 && mkdir -p /models && chown 1000:1000 /models
USER 1000
EXPOSE 8000 8080
CMD ["uvicorn", "services.ingest_api.app:app", "--host", "0.0.0.0", "--port", "8000"]
