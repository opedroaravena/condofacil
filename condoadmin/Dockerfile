# CondoAdmin · Django + gunicorn · python:3.12-slim-bookworm (arm64/amd64)
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TZ=America/Sao_Paulo

# Pango/HarfBuzz/fontconfig para o WeasyPrint + uma fonte (DejaVu) para os PDFs.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz0b libharfbuzz-subset0 \
      libfontconfig1 fonts-dejavu-core tzdata \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml ./
COPY condoadmin ./condoadmin
COPY contas ./contas
COPY cadastro ./cadastro
COPY financeiro ./financeiro
COPY chamados ./chamados
COPY reservas ./reservas
COPY relatorios ./relatorios
RUN pip install --no-cache-dir .

COPY manage.py ./
COPY templates ./templates
COPY static ./static
# collectstatic só precisa de settings válidos; os valores reais vêm do compose.
RUN SECRET_KEY=build TOTP_ENCRYPTION_KEY=build DATABASE_URL=postgres://x@localhost/x \
    OTEL_SDK_DISABLED=true python manage.py collectstatic --noinput -v 0

RUN useradd --system --uid 10001 --home /app condoadmin \
 && mkdir -p /app/media && chown condoadmin /app/media
USER condoadmin

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status == 200 else 1)"
# Workers/threads vêm de GUNICORN_CMD_ARGS (compose). Sem --preload: o OTel é
# configurado em cada worker, depois do fork (condoadmin/wsgi.py).
CMD ["gunicorn", "condoadmin.wsgi:application", "--bind", "0.0.0.0:8000", \
     "--access-logfile", "-", "--forwarded-allow-ips", "*"]
