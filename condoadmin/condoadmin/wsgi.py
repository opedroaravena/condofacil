import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "condoadmin.settings")

from condoadmin.otel import configurar_telemetria  # noqa: E402

# Antes de get_wsgi_application: o DjangoInstrumentor injeta seu middleware nos settings.
configurar_telemetria()

from django.core.wsgi import get_wsgi_application  # noqa: E402

application = get_wsgi_application()
