"""Processo descartável: lê HTML do stdin e escreve o PDF no stdout.

Não importa Django nem OTel; só o WeasyPrint. Executado por condoadmin/pdf.py.
"""

import sys


def main():
    html = sys.stdin.buffer.read().decode()
    from weasyprint import HTML

    sys.stdout.buffer.write(HTML(string=html, base_url=None).write_pdf())


if __name__ == "__main__":
    main()
