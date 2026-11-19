"""Nomes de pessoas com frequências aproximadas do Censo IBGE 2010 (milhares de pessoas).

Os pesos vêm da tabela de nomes do IBGE (Censo 2010) e da frequência de sobrenomes no
Brasil, arredondados. São usados como pesos relativos, não como contagens.
"""
from __future__ import annotations

import random

from .util import Escolha

FEMININOS = {
    "Maria": 11734, "Ana": 3079, "Francisca": 725, "Antônia": 588, "Adriana": 565,
    "Juliana": 562, "Márcia": 551, "Fernanda": 531, "Patrícia": 529, "Aline": 509,
    "Sandra": 479, "Camila": 469, "Amanda": 466, "Bruna": 459, "Jéssica": 456,
    "Letícia": 434, "Júlia": 430, "Luciana": 429, "Vanessa": 417, "Mariana": 381,
    "Gabriela": 380, "Vera": 357, "Vitória": 347, "Larissa": 346, "Cláudia": 343,
    "Beatriz": 337, "Rita": 313, "Luana": 309, "Sônia": 300, "Renata": 297,
    "Eliane": 296, "Josefa": 288, "Simone": 285, "Natália": 276, "Cristiane": 269,
    "Carla": 266, "Débora": 259, "Rosângela": 255, "Jaqueline": 250, "Rosa": 247,
    "Daniela": 244, "Aparecida": 240, "Marlene": 236, "Terezinha": 230, "Raimunda": 228,
    "Andréia": 224, "Fabiana": 222, "Lúcia": 220, "Raquel": 216, "Ângela": 214,
    "Rafaela": 211, "Joana": 207, "Luzia": 203, "Elaine": 200, "Daniele": 197,
    "Regina": 195, "Daiane": 190, "Sara": 188, "Carolina": 186, "Tatiane": 182,
    "Priscila": 180, "Isabela": 176, "Helena": 160, "Lívia": 120, "Paula": 150,
    "Viviane": 148, "Thaís": 145, "Silvana": 140, "Kátia": 138, "Mônica": 135,
    "Denise": 132, "Cecília": 70, "Heloísa": 60, "Laura": 90, "Alice": 80,
}
MASCULINOS = {
    "José": 5732, "João": 2971, "Antônio": 2575, "Francisco": 1772, "Carlos": 1490,
    "Paulo": 1424, "Pedro": 1220, "Lucas": 1128, "Luiz": 1104, "Marcos": 1103,
    "Luís": 936, "Gabriel": 932, "Rafael": 821, "Daniel": 712, "Marcelo": 693,
    "Bruno": 668, "Eduardo": 631, "Felipe": 616, "Raimundo": 610, "Rodrigo": 598,
    "Manoel": 589, "Mateus": 552, "André": 537, "Fernando": 516, "Fábio": 508,
    "Leonardo": 496, "Gustavo": 493, "Guilherme": 485, "Leandro": 480, "Tiago": 467,
    "Anderson": 456, "Ricardo": 453, "Márcio": 449, "Jorge": 439, "Sebastião": 428,
    "Alexandre": 422, "Roberto": 418, "Edson": 406, "Diego": 401, "Vítor": 390,
    "Sérgio": 389, "Cláudio": 383, "Matheus": 378, "Thiago": 375, "Geraldo": 369,
    "Adriano": 362, "Luciano": 357, "Júlio": 353, "Renato": 348, "Alex": 346,
    "Vinícius": 342, "Rogério": 339, "Samuel": 336, "Ronaldo": 333, "Mário": 330,
    "Flávio": 325, "Igor": 300, "Douglas": 290, "Davi": 285, "Manuel": 280,
    "Jefferson": 270, "Wellington": 260, "Henrique": 250, "Caio": 200, "Otávio": 120,
    "Murilo": 110, "Heitor": 60, "Arthur": 150, "Wagner": 180,
}
# Primeiros nomes que muito frequentemente aparecem compostos
COMPOSTOS = {
    "Maria": (0.72, ["Aparecida", "José", "de Fátima", "das Graças", "Eduarda", "Clara", "Luiza",
                     "Helena", "Cristina", "Lúcia", "Fernanda", "Júlia", "Alice", "Teresa",
                     "Cecília", "do Carmo", "de Lourdes", "Beatriz", "Vitória", "Isabel"]),
    "Ana": (0.45, ["Paula", "Carolina", "Luiza", "Clara", "Beatriz", "Júlia", "Cristina",
                   "Lúcia", "Cláudia", "Maria", "Laura", "Flávia"]),
    "José": (0.4, ["Carlos", "Roberto", "Antônio", "Luiz", "Ricardo", "Augusto", "Eduardo",
                   "Henrique", "Maria", "Paulo"]),
    "João": (0.4, ["Pedro", "Paulo", "Vítor", "Gabriel", "Carlos", "Marcos", "Lucas", "Guilherme"]),
    "Luiz": (0.3, ["Carlos", "Fernando", "Henrique", "Antônio", "Gustavo", "Eduardo"]),
    "Carlos": (0.25, ["Eduardo", "Alberto", "Henrique", "Roberto", "Augusto"]),
    "Paulo": (0.15, ["Roberto", "César", "Henrique", "Sérgio"]),
    "Antônio": (0.2, ["Carlos", "Marcos", "José", "Augusto"]),
}
SOBRENOMES = {
    "Silva": 100, "Santos": 70, "Oliveira": 52, "Souza": 40, "Sousa": 10, "Rodrigues": 30,
    "Ferreira": 29, "Alves": 28, "Pereira": 27, "Lima": 26, "Gomes": 24, "Costa": 22,
    "Ribeiro": 21, "Martins": 20, "Carvalho": 19, "Araújo": 18, "Almeida": 17, "Lopes": 16,
    "Soares": 15, "Fernandes": 15, "Vieira": 14, "Barbosa": 14, "Rocha": 13, "Dias": 13,
    "Nascimento": 13, "Andrade": 12, "Moreira": 12, "Nunes": 11, "Marques": 11, "Machado": 10,
    "Mendes": 10, "Freitas": 10, "Cardoso": 9, "Ramos": 9, "Gonçalves": 9, "Santana": 8,
    "Teixeira": 8, "Batista": 8, "Melo": 7, "Barros": 6, "Reis": 6, "Monteiro": 6, "Moura": 6,
    "Correia": 6, "Pinto": 6, "Castro": 6, "Campos": 6, "Cavalcanti": 5, "Borges": 5,
    "Azevedo": 5, "Cunha": 5, "Pires": 5, "Duarte": 5, "Miranda": 5, "Moraes": 5,
    "Conceição": 5, "Rezende": 4, "Medeiros": 4, "Xavier": 4, "Fonseca": 4, "Coelho": 4,
    "Brito": 4, "Tavares": 4, "Bezerra": 4, "Farias": 4, "Matos": 4, "Leite": 4, "Viana": 4,
    "Garcia": 4, "Guimarães": 4, "Nogueira": 4, "Sampaio": 3, "Siqueira": 3, "Peixoto": 3,
    "Aguiar": 3, "Macedo": 3, "Paiva": 3, "Prado": 3, "Rios": 3, "Queiroz": 3, "Bueno": 3,
    "Assis": 3, "Franco": 3, "Toledo": 2, "Rossi": 2, "Ferraz": 2, "Amaral": 2, "Lacerda": 2,
    # imigração (forte em SP)
    "Yamamoto": 0.8, "Tanaka": 0.8, "Nakamura": 0.7, "Sato": 0.8, "Suzuki": 0.7, "Watanabe": 0.6,
    "Ferrari": 0.8, "Romano": 0.7, "Lombardi": 0.5, "Russo": 0.6, "Esposito": 0.4,
    "Haddad": 0.6, "Khoury": 0.4, "Saad": 0.4, "Schmidt": 0.5, "Müller": 0.4,
}
_COM_PARTICULA = {"Silva": ("da", 0.4), "Santos": ("dos", 0.4), "Conceição": ("da", 1.0),
                  "Nascimento": ("do", 0.25), "Costa": ("da", 0.2)}

_fem = Escolha(FEMININOS, FEMININOS.values())
_mas = Escolha(MASCULINOS, MASCULINOS.values())
_sob = Escolha(SOBRENOMES, SOBRENOMES.values())


def primeiro_nome(rng: random.Random, feminino: bool) -> str:
    n = (_fem if feminino else _mas)(rng)
    comp = COMPOSTOS.get(n)
    if comp and rng.random() < comp[0]:
        n = f"{n} {rng.choice(comp[1])}"
    return n


def _com_particula(rng: random.Random, s: str) -> str:
    p = _COM_PARTICULA.get(s)
    return f"{p[0]} {s}" if p and rng.random() < p[1] else s


def sobrenomes(rng: random.Random) -> list[str]:
    k = rng.choices([1, 2, 3], weights=[35, 58, 7])[0]
    out: list[str] = []
    while len(out) < k:
        s = _sob(rng)
        if s not in out:
            out.append(s)
    return out


def nome_completo(rng: random.Random, feminino: bool, herdar: list[str] | None = None) -> tuple[str, list[str]]:
    """Nome completo. `herdar` passa sobrenomes da família (cônjuge/filho)."""
    sob = sobrenomes(rng)
    if herdar:
        sob = (sob[:1] if rng.random() < 0.6 else []) + [herdar[-1]]
        sob = list(dict.fromkeys(sob))
    nome = " ".join([primeiro_nome(rng, feminino)] + [_com_particula(rng, s) for s in sob])
    return nome, sob
