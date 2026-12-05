"""Geração de imagem e vídeo pelo gateway do Passe1.

O catálogo (modelos, rotas e preços em reais) vem sempre do gateway, nunca
fica fixo aqui. Tudo recebe o cliente httpx pronto, para os testes usarem um
servidor falso.
"""
from __future__ import annotations

import base64
import mimetypes
import os
import re
import sys
import time
import unicodedata
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Callable

import httpx

PASTA_PADRAO = "passe1-midia"
TIMEOUT_IMAGEM = 240.0
TIMEOUT_CURTO = 30.0
TIMEOUT_DOWNLOAD = 300.0
MAX_REFERENCIA = 20 * 1024 * 1024
INTERVALO_VIDEO = 4.0
ESPERA_MAXIMA_VIDEO = 15 * 60
MAX_PREVIA = 8 * 1024 * 1024
ASSINATURAS = ((b"\x89PNG\r\n\x1a\n", "png"), (b"\xff\xd8\xff", "jpg"), (b"RIFF", "webp"), (b"GIF8", "gif"))


class ErroMidia(Exception):
    """Falha que o usuário precisa ler; a mensagem já vai pronta para o terminal."""


def _brl(valor: Decimal) -> str:
    texto = f"{valor.quantize(Decimal('0.0001'))}".replace(".", ",")
    return f"R$ {texto}"


def _decimal(texto) -> Decimal | None:
    try:
        valor = Decimal(str(texto))
    except (InvalidOperation, ValueError):
        return None
    return valor if valor.is_finite() and 0 <= valor <= 100000 else None


def buscar_catalogo(cliente: httpx.Client) -> list[dict]:
    """Modelos de mídia ligados, com preço por unidade, do gateway."""
    try:
        resp = cliente.get("/api/recarga/precos", timeout=TIMEOUT_CURTO)
    except httpx.HTTPError as exc:
        raise ErroMidia(f"Não consegui falar com o gateway ({exc.__class__.__name__}).") from None
    if resp.status_code != 200:
        raise ErroMidia(f"Não consegui ler o catálogo de mídia (HTTP {resp.status_code}).")
    try:
        itens = resp.json().get("midia", [])
    except (ValueError, AttributeError):
        itens = []
    return [limpar(i) for i in itens if _item_valido(i)]


_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}")


def _item_valido(i) -> bool:
    return isinstance(i, dict) and i.get("tipo") in ("image", "video") and isinstance(i.get("modelo"), str) and bool(_ID.fullmatch(i["modelo"]))


def limpar(item: dict) -> dict:
    """Tudo que o servidor manda e vai para o terminal passa por padrão estrito (sem escape de terminal)."""
    precos = []
    for p in item.get("precos", []):
        if isinstance(p, dict) and _ID.fullmatch(str(p.get("operacao", ""))) and _ID.fullmatch(str(p.get("resolucao", "x"))):
            precos.append({"operacao": p["operacao"], "resolucao": str(p.get("resolucao", "")), "brl": p.get("brl")})
    unidade = item.get("unidade")
    return {"modelo": item["modelo"], "tipo": item["tipo"], "precos": precos,
            "unidade": unidade if isinstance(unidade, str) and re.fullmatch(r"[a-zA-Zçãé ]{1,20}", unidade) else "unidade"}


def preco_unitario(item: dict, operacao: str, resolucao: str | None) -> tuple[Decimal, str]:
    """(preço por unidade, resolução usada). A operação 'edit' cai em 'generate' se o modelo não a lista."""
    tabela = [p for p in item.get("precos", []) if isinstance(p, dict)]
    for op in (operacao, "generate"):
        linhas = [p for p in tabela if p.get("operacao") == op]
        if resolucao:
            linhas = [p for p in linhas if str(p.get("resolucao", "")).upper() == resolucao.upper()]
        for linha in linhas:
            valor = _decimal(linha.get("brl"))
            if valor is not None:
                return valor, str(linha.get("resolucao") or "")
    suf = f" em {resolucao}" if resolucao else ""
    raise ErroMidia(f"O modelo {item['modelo']} não tem preço para essa operação{suf}.")


def escolher_modelo(catalogo: list[dict], tipo: str, pedido: str | None) -> dict:
    do_tipo = [i for i in catalogo if i["tipo"] == tipo]
    nome = "imagem" if tipo == "image" else "vídeo"
    if not do_tipo:
        raise ErroMidia(f"Nenhum modelo de {nome} está ligado agora.")
    if pedido:
        for item in do_tipo:
            if item["modelo"] == pedido:
                return item
        ids = ", ".join(i["modelo"] for i in do_tipo)
        raise ErroMidia(f"Modelo de {nome} desconhecido: {pedido}. Disponíveis: {ids}.")
    if len(do_tipo) > 1:
        ids = ", ".join(i["modelo"] for i in do_tipo)
        raise ErroMidia(f"Escolha o modelo com --modelo. Disponíveis: {ids}.")
    return do_tipo[0]


def listar(catalogo: list[dict]) -> list[str]:
    linhas = []
    for item in catalogo:
        for p in item.get("precos", []):
            valor = _decimal(p.get("brl"))
            if valor is None:
                continue
            unidade = item.get("unidade") or "unidade"
            tipo = "imagem" if item["tipo"] == "image" else "vídeo"
            linhas.append(f"  - {item['modelo']} [{tipo}] {p.get('operacao', '')} {p.get('resolucao', '')}: {_brl(valor)} por {unidade}")
    return linhas


def _detectar_extensao(dados: bytes, padrao: str) -> str:
    for assinatura, ext in ASSINATURAS:
        if dados.startswith(assinatura):
            if ext == "webp" and dados[8:12] != b"WEBP":
                continue
            return ext
    return padrao


def _slug(prompt: str) -> str:
    texto = re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", prompt.lower()).encode("ascii", "ignore").decode()).strip("-")
    return texto[:32].strip("-") or "midia"


def salvar(dados: bytes, pasta: Path, prompt: str, indice: int, padrao: str, agora: datetime | None = None) -> Path:
    """Grava sem sobrescrever nada: se o nome existir, procura o próximo livre."""
    pasta.mkdir(parents=True, exist_ok=True)
    carimbo = (agora or datetime.now()).strftime("%Y%m%d-%H%M%S")
    ext = _detectar_extensao(dados, padrao)
    base = f"{carimbo}-{_slug(prompt)}-{indice}"
    for tentativa in range(100):
        nome = f"{base}{'' if tentativa == 0 else f'-{tentativa}'}.{ext}"
        caminho = pasta / nome
        try:
            with open(caminho, "xb") as arq:
                arq.write(dados)
        except FileExistsError:
            continue
        return caminho
    raise ErroMidia(f"Não consegui criar um nome livre em {pasta}.")


def previa(caminho: Path, dados: bytes, saida=None, ambiente: dict | None = None) -> bool:
    """Mostra a imagem no terminal se ele souber (iTerm2 ou kitty). Devolve se mostrou."""
    saida = saida or sys.stdout
    env = os.environ if ambiente is None else ambiente
    if not saida.isatty() or len(dados) > MAX_PREVIA:
        return False
    b64 = base64.b64encode(dados).decode()
    if env.get("TERM_PROGRAM") in ("iTerm.app", "WezTerm"):
        nome = base64.b64encode(caminho.name.encode()).decode()
        saida.write(f"\033]1337;File=name={nome};size={len(dados)};inline=1:{b64}\a\n")
    elif env.get("KITTY_WINDOW_ID") or env.get("TERM") == "xterm-kitty":
        if dados[:8] != b"\x89PNG\r\n\x1a\n":
            return False
        blocos = [b64[i:i + 4096] for i in range(0, len(b64), 4096)]
        for n, bloco in enumerate(blocos):
            mais = 1 if n < len(blocos) - 1 else 0
            ctrl = f"a=T,f=100,m={mais}" if n == 0 else f"m={mais}"
            saida.write(f"\033_G{ctrl};{bloco}\033\\")
        saida.write("\n")
    else:
        return False
    saida.flush()
    return True


def _msg_erro(resp: httpx.Response, falha_401: Callable[[str, str], str]) -> str:
    try:
        erro = resp.json().get("error", {})
        codigo, detalhe = str(erro.get("code", "")), str(erro.get("message", ""))
    except (ValueError, AttributeError):
        codigo, detalhe = "", ""
    if resp.status_code == 401:
        return falha_401(codigo, detalhe)
    if resp.status_code == 402:
        return "Saldo pago insuficiente. Mídia só usa saldo pago (sem bônus). Recarregue em https://passe.dehor.com.br/comprar."
    return detalhe or f"O gateway respondeu HTTP {resp.status_code}."


def _ler_referencia(caminho: str) -> tuple[str, bytes, str]:
    arq = Path(caminho).expanduser()
    try:
        dados = arq.read_bytes()
    except OSError as exc:
        raise ErroMidia(f"Não consegui ler a referência {caminho}: {exc.strerror or exc}.") from None
    if len(dados) > MAX_REFERENCIA:
        raise ErroMidia("A imagem de referência passa de 20 MB.")
    if _detectar_extensao(dados, "") not in ("png", "jpg", "webp"):
        raise ErroMidia("A referência precisa ser PNG, JPEG ou WebP.")
    tipo = mimetypes.guess_type(arq.name)[0] or "image/png"
    return arq.name, dados, tipo


def gerar_imagens(cliente: httpx.Client, chave: str, modelo: str, prompt: str, n: int, resolucao: str | None,
                  referencia: str | None, falha_401: Callable[[str, str], str]) -> list[bytes]:
    cab = {"Authorization": f"Bearer {chave}"}
    corpo = {"model": modelo, "prompt": prompt, "n": n, "response_format": "b64_json"}
    if resolucao:
        corpo["resolution"] = resolucao.upper()
    try:
        if referencia:
            nome, dados, tipo = _ler_referencia(referencia)
            form = {k: str(v) for k, v in corpo.items()}
            resp = cliente.post("/images/edits", data=form, files=[("image", (nome, dados, tipo))], headers=cab, timeout=TIMEOUT_IMAGEM)
        else:
            resp = cliente.post("/images/generations", json=corpo, headers=cab, timeout=TIMEOUT_IMAGEM)
    except httpx.HTTPError as exc:
        raise ErroMidia(f"A geração não terminou ({exc.__class__.__name__}). Confira o saldo antes de tentar de novo.") from None
    if resp.status_code != 200:
        raise ErroMidia(_msg_erro(resp, falha_401))
    try:
        itens = resp.json().get("data", [])
        imagens = [base64.b64decode(i["b64_json"], validate=True) for i in itens if isinstance(i, dict) and i.get("b64_json")]
    except (ValueError, AttributeError, TypeError):
        imagens = []
    if not imagens:
        raise ErroMidia("O gateway não devolveu nenhuma imagem.")
    return imagens


def gerar_video(cliente: httpx.Client, chave: str, modelo: str, prompt: str, segundos: int, resolucao: str | None,
                referencia: str | None, falha_401: Callable[[str, str], str],
                progresso: Callable[[str], None] = print, dormir: Callable[[float], None] | None = None,
                relogio: Callable[[], float] = time.monotonic) -> bytes:
    cab = {"Authorization": f"Bearer {chave}"}
    corpo = {"model": modelo, "prompt": prompt, "seconds": segundos}
    if resolucao:
        corpo["resolution"] = resolucao
    try:
        if referencia:
            nome, dados, tipo = _ler_referencia(referencia)
            form = {k: str(v) for k, v in corpo.items()}
            resp = cliente.post("/videos", data=form, files=[("input_reference", (nome, dados, tipo))], headers=cab, timeout=TIMEOUT_CURTO)
        else:
            resp = cliente.post("/videos", json=corpo, headers=cab, timeout=TIMEOUT_CURTO)
    except httpx.HTTPError as exc:
        raise ErroMidia(f"Não consegui criar o vídeo ({exc.__class__.__name__}).") from None
    if resp.status_code not in (200, 201, 202):
        raise ErroMidia(_msg_erro(resp, falha_401))
    try:
        jid = str(resp.json()["id"])
    except (ValueError, KeyError, TypeError):
        raise ErroMidia("O gateway não devolveu o id do vídeo.") from None
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", jid):
        raise ErroMidia("O gateway devolveu um id de vídeo inválido.")
    limite = relogio() + ESPERA_MAXIMA_VIDEO
    ultimo = -1
    while True:
        try:
            st = cliente.get(f"/videos/{jid}", headers=cab, timeout=TIMEOUT_CURTO)
        except httpx.HTTPError as exc:
            raise ErroMidia(f"Perdi a conexão ao acompanhar o vídeo {jid} ({exc.__class__.__name__}).") from None
        if st.status_code != 200:
            raise ErroMidia(_msg_erro(st, falha_401))
        info = st.json() if st.headers.get("content-type", "").startswith("application/json") else {}
        estado = str(info.get("status", ""))
        if estado == "completed":
            break
        if estado in ("failed", "expired", "unpaid", "deleted"):
            raise ErroMidia("O vídeo não ficou pronto. Nada foi cobrado." if estado == "failed" else f"O vídeo terminou como '{estado}'.")
        pct = info.get("progress")
        if isinstance(pct, int) and pct != ultimo:
            ultimo = pct
            progresso(f"Gerando vídeo: {pct}%")
        if relogio() > limite:
            raise ErroMidia(f"O vídeo {jid} passou de 15 minutos. Veja o saldo e tente de novo.")
        (dormir or time.sleep)(INTERVALO_VIDEO)
    try:
        arq = cliente.get(f"/videos/{jid}/content", headers=cab, timeout=TIMEOUT_DOWNLOAD)
    except httpx.HTTPError as exc:
        raise ErroMidia(f"Não consegui baixar o vídeo {jid} ({exc.__class__.__name__}).") from None
    if arq.status_code != 200 or not arq.content:
        raise ErroMidia(_msg_erro(arq, falha_401))
    return arq.content
