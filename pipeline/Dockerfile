# Imagem única para os dois processos (o compose escolhe o comando):
#   python -m pipeline.relay   |   python -m pipeline.consumer
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TZ=America/Sao_Paulo \
    # Menos arenas do malloc = RSS menor em processos com poucas threads
    MALLOC_ARENA_MAX=2

WORKDIR /app
COPY pyproject.toml ./
COPY pipeline ./pipeline
RUN pip install --no-cache-dir . \
 && useradd --system --uid 10010 --no-create-home --shell /usr/sbin/nologin pipeline \
 && rm -rf /app/pipeline /root/.cache

USER pipeline
# Sem porta exposta: os dois processos só falam com Postgres, Kafka e o collector.
CMD ["python", "-m", "pipeline.relay"]
