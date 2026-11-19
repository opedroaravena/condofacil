"""HTML → PDF com WeasyPrint, fora do worker do gunicorn.

Medido (macOS arm64, Python 3.12): só o `import weasyprint` custa ~45 MB e a
primeira renderização leva o worker de ~75 MB para ~150 MB, memória que o
processo não devolve. Com 2 workers no limite de 224 MB isso não cabe. Por isso,
por padrão (PDF_EM_SUBPROCESSO=true), cada PDF é gerado num interpretador novo
(`python -I condoadmin/pdf_worker.py`, que importa só o WeasyPrint, de forma
preguiçosa) e o processo termina ao fim: o worker continua com ~75 MB. Um flock
garante no máximo um gerador por container. Custo: ~0,5 s a mais por PDF.

Com PDF_EM_SUBPROCESSO=false o WeasyPrint é importado preguiçosamente no
próprio worker (primeira geração), como no desenho original.
"""

import base64
import fcntl
import logging
import os
import subprocess
import sys
import tempfile
import threading
from contextlib import contextmanager

logger = logging.getLogger("condoadmin.pdf")
_lock_thread = threading.Lock()
_ARQUIVO_LOCK = os.path.join(tempfile.gettempdir(), "condoadmin-pdf.lock")
_WORKER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pdf_worker.py")
TIMEOUT_S = 25  # abaixo do --timeout 30 do gunicorn


class ErroPDF(RuntimeError):
    pass


def svg_data_uri(svg: str) -> str:
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


def _em_subprocesso() -> bool:
    return os.environ.get("PDF_EM_SUBPROCESSO", "true").strip().lower() != "false"


@contextmanager
def _um_por_container():
    with _lock_thread, open(_ARQUIVO_LOCK, "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def html_para_pdf(html: str) -> bytes:
    if not _em_subprocesso():
        with _lock_thread:
            from weasyprint import HTML  # import preguiçoso

            return HTML(string=html, base_url=None).write_pdf()
    with _um_por_container():
        try:
            # -I: sem PYTHON*, sem site do usuário e sem o diretório do script no path
            r = subprocess.run([sys.executable, "-I", _WORKER], input=html.encode(),
                               capture_output=True, timeout=TIMEOUT_S, check=False)
        except subprocess.TimeoutExpired as e:
            raise ErroPDF("tempo esgotado gerando PDF") from e
    if r.returncode != 0 or not r.stdout.startswith(b"%PDF"):
        logger.error("falha ao gerar PDF", extra={"acao": "gerar_pdf", "codigo": r.returncode,
                                                  "stderr": r.stderr.decode(errors="replace")[-2000:]})
        raise ErroPDF("falha ao gerar PDF")
    return r.stdout
