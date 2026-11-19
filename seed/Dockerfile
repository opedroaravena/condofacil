FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=America/Sao_Paulo

WORKDIR /app
COPY pyproject.toml ./
COPY seed ./seed
RUN pip install --no-cache-dir . \
    && useradd --create-home --uid 10001 seed \
    && chown seed /app
USER seed

# Carga: docker compose run --rm seed            (python -m seed)
# Backfill: docker compose run --rm seed python -m seed.backfill
CMD ["python", "-m", "seed"]
