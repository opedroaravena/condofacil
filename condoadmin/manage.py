#!/usr/bin/env python
import os
import sys


def main():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "condoadmin.settings")
    from django.core.management import execute_from_command_line

    if len(sys.argv) > 1 and sys.argv[1] == "runserver":
        from condoadmin.otel import configurar_telemetria

        configurar_telemetria()
    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
