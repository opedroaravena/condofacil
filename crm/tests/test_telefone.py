import pytest

from app.telefone import formatar, normalizar


@pytest.mark.parametrize("bruto,esperado", [
    ("5511987654321", "5511987654321"),
    ("+55 (11) 98765-4321", "5511987654321"),
    ("+55 11 9 8765 4321", "5511987654321"),
    ("(11) 98765-4321", "5511987654321"),
    ("11987654321", "5511987654321"),
    ("011 98765-4321", "5511987654321"),
    ("0xx11 98765-4321", "5511987654321"),
    ("015 11 98765-4321", "5511987654321"),   # código de operadora
    ("0055 11 98765-4321", "5511987654321"),
    ("(11) 3456-7890", "551134567890"),       # fixo
    ("1187654321", "5511987654321"),          # celular antigo sem o nono dígito
    ("21.2345.6789", "552123456789"),
])
def test_normaliza_formatos_br(bruto, esperado):
    assert normalizar(bruto) == esperado


@pytest.mark.parametrize("bruto", [
    "", None, "abc", "123", "+1 415 555 0100", "(10) 98765-4321", "(11) 1234-5678",
    "5511987654321999", "11 98765-43a1",
])
def test_rejeita_invalidos(bruto):
    assert normalizar(bruto) is None


def test_formatar():
    assert formatar("5511987654321") == "(11) 98765-4321"
    assert formatar("551134567890") == "(11) 3456-7890"
