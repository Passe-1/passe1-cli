"""Retomada de sessões: --continue (última da pasta) e --resume [id] (lista)."""
from __future__ import annotations

import json
import os
import re
import subprocess
from datetime import datetime
from pathlib import Path

ID_SESSAO = re.compile(r"ses_[A-Za-z0-9_-]+")


def eh_id(valor) -> bool:
    return isinstance(valor, str) and ID_SESSAO.fullmatch(valor) is not None


def _norm(caminho) -> str:
    return os.path.normcase(os.path.normpath(str(caminho)))


def sessoes_da_pasta(binario, ambiente, pasta) -> list[dict]:
    """Sessões da pasta, da mais recente para a mais antiga."""
    saida = subprocess.run(
        [str(binario), "session", "list", "--format", "json", "--pure"],
        env=ambiente, capture_output=True, text=True, timeout=30, check=True,
    ).stdout
    return filtrar(json.loads(saida) if saida.strip() else [], pasta)


def filtrar(sessoes, pasta) -> list[dict]:
    if not isinstance(sessoes, list):
        raise TypeError("lista inválida")
    alvo = _norm(Path(pasta).resolve())
    itens = [
        s for s in sessoes
        if isinstance(s, dict) and eh_id(s.get("id")) and isinstance(s.get("directory"), str)
        and _norm(s["directory"]) == alvo and "subagent)" not in str(s.get("title", ""))
    ]
    return sorted(itens, key=lambda s: s.get("updated") if type(s.get("updated")) in (int, float) else 0, reverse=True)


def _quando(ms) -> str:
    try:
        return datetime.fromtimestamp(ms / 1000).strftime("%d/%m %H:%M")
    except (TypeError, ValueError, OverflowError, OSError):
        return "--/-- --:--"


def _titulo(sessao) -> str:
    titulo = str(sessao.get("title") or "sem título")
    if titulo.startswith("New session - "):
        titulo = "sem título"
    return "".join(c for c in titulo if c.isprintable())[:60]


def escolher(sessoes, entrada=input, saida=print):
    """Mostra a lista e devolve o id escolhido, ou None se cancelar."""
    saida("Sessões desta pasta:")
    for i, s in enumerate(sessoes[:20], 1):
        saida(f"  {i:>2}. {_quando(s.get('updated'))}  {_titulo(s)}  ({s['id']})")
    try:
        resposta = entrada("Número da sessão (Enter cancela): ").strip()
    except (EOFError, KeyboardInterrupt):
        return None
    if resposta.isdigit() and 1 <= int(resposta) <= min(len(sessoes), 20):
        return sessoes[int(resposta) - 1]["id"]
    if resposta:
        saida("Escolha inválida; nada foi aberto.")
    return None


def resolver(pedido, sessoes, *, interativo, entrada=input, saida=print):
    """pedido: True (último/lista) ou um id. Devolve (id, erro)."""
    if eh_id(pedido):
        if any(s["id"] == pedido for s in sessoes):
            return pedido, None
        return None, "Sessão não encontrada nesta pasta."
    if not sessoes:
        return None, "Nenhuma sessão salva nesta pasta."
    if pedido == "ultima":
        return sessoes[0]["id"], None
    if not interativo:
        return None, "Informe o id da sessão ou use um terminal interativo."
    escolhido = escolher(sessoes, entrada, saida)
    return (escolhido, None) if escolhido else (None, "Nenhuma sessão aberta.")
