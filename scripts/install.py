"""Instala o wheel do Passe1 compatível com a plataforma, a partir da release pública."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit
from urllib.error import HTTPError
from urllib.request import Request, urlopen

API = "https://api.github.com/repos/Passe-1/passe1-cli/releases?per_page=20"
PREFIXO = "/Passe-1/passe1-cli/releases/download/"
IDENTIDADE = r"^https://github\.com/Passe-1/passe1-cli/\.github/workflows/release\.yml@refs/tags/v[0-9]+\.[0-9]+\.[0-9]+$"
EMISSOR = "https://token.actions.githubusercontent.com"
LIMITE_BAIXA = 400 * 1024 * 1024


class SemAssinatura(RuntimeError):
    """A release não publicou SHA256SUMS assinado (releases antigas)."""


def baixar(url, destino, limite=LIMITE_BAIXA):
    """Baixa só de github.com por https, com teto de tamanho."""
    partes = urlsplit(url)
    if partes.scheme != "https" or partes.netloc != "github.com" or not partes.path.startswith(PREFIXO):
        raise RuntimeError("Origem de download não permitida.")
    req = Request(url, headers={"User-Agent": "passe1-installer"})
    total = 0
    try:
        with urlopen(req, timeout=60) as resposta, open(destino, "wb") as arquivo:
            while True:
                bloco = resposta.read(1 << 20)
                if not bloco:
                    break
                total += len(bloco)
                if total > limite:
                    raise RuntimeError("Download maior que o esperado.")
                arquivo.write(bloco)
    except HTTPError as exc:
        if exc.code == 404:
            raise SemAssinatura("arquivo ausente na release") from exc
        raise


def sha256(caminho):
    resumo = hashlib.sha256()
    with open(caminho, "rb") as arquivo:
        for bloco in iter(lambda: arquivo.read(1 << 20), b""):
            resumo.update(bloco)
    return resumo.hexdigest()


def hash_esperado(sums, nome):
    for linha in Path(sums).read_text(encoding="utf-8").splitlines():
        m = re.fullmatch(r"([0-9a-f]{64}) [ *]?(\S+)", linha.strip())
        if m and m.group(2) == nome:
            return m.group(1)
    raise RuntimeError(f"{nome} não consta no SHA256SUMS da release.")


def verificar_assinatura(sums, bundle, cosign):
    """Confere com cosign que o SHA256SUMS veio do workflow de release deste repositório."""
    resultado = subprocess.run(
        [cosign, "verify-blob", "--bundle", str(bundle), "--certificate-identity-regexp", IDENTIDADE,
         "--certificate-oidc-issuer", EMISSOR, str(sums)],
        capture_output=True, text=True,
    )
    if resultado.returncode != 0:
        raise RuntimeError("Assinatura da release inválida; nada foi instalado.")


def baixar_e_verificar(tag, url, pasta, cosign=None):
    """Baixa o wheel e confere SHA-256 e, havendo cosign, a assinatura. Devolve o caminho local."""
    nome = url.rsplit("/", 1)[1]
    wheel = Path(pasta) / nome
    try:
        baixar(url, wheel)
    except SemAssinatura as exc:
        raise RuntimeError("O wheel não está mais disponível na release.") from exc
    base = f"https://github.com{PREFIXO}{tag}/"
    sums, bundle = Path(pasta) / "SHA256SUMS", Path(pasta) / "SHA256SUMS.sigstore.json"
    exigir = os.environ.get("PASSE1_EXIGIR_ASSINATURA") == "1"
    try:
        baixar(base + "SHA256SUMS", sums, 1 << 20)
        baixar(base + "SHA256SUMS.sigstore.json", bundle, 1 << 20)
    except SemAssinatura:
        if exigir:
            raise RuntimeError("A release não tem assinatura e PASSE1_EXIGIR_ASSINATURA=1.")
        print("Release sem assinatura publicada; instalando sem verificar.")
        return wheel
    if sha256(wheel) != hash_esperado(sums, nome):
        raise RuntimeError("O SHA-256 do wheel não confere; nada foi instalado.")
    if cosign:
        verificar_assinatura(sums, bundle, cosign)
        print("Assinatura Sigstore verificada.")
    elif exigir:
        raise RuntimeError("PASSE1_EXIGIR_ASSINATURA=1 exige o cosign instalado (https://docs.sigstore.dev/cosign/).")
    else:
        print("SHA-256 conferido. Para verificar também a assinatura, instale o cosign e rode de novo.")
    return wheel


def selecionar(release, tags):
    try:
        from pip._vendor.packaging.utils import parse_wheel_filename
        from pip._vendor.packaging.version import Version
    except ImportError as exc:
        raise RuntimeError("Python precisa de pip para identificar o wheel compatível.") from exc
    versao = Version(str(release.get("tag_name", "")).removeprefix("v"))
    ordem = {tag: indice for indice, tag in enumerate(tags)}
    candidatos = []
    for asset in release.get("assets", []):
        nome, url = asset.get("name", ""), asset.get("browser_download_url", "")
        try:
            pacote, v, _, wheel_tags = parse_wheel_filename(nome)
            destino = urlsplit(url)
            if pacote != "passe1" or v != versao or destino.scheme != "https" or destino.netloc != "github.com" or not destino.path.startswith(PREFIXO) or not destino.path.endswith("/" + nome):
                continue
            indice = min((ordem[t] for t in wheel_tags if t in ordem), default=None)
            if indice is not None:
                candidatos.append((indice, url))
        except (TypeError, ValueError):
            continue
    if not candidatos:
        raise RuntimeError("Não há wheel compatível com este Python e sistema nesta release.")
    return min(candidatos)[1]


def escolher_release(releases, tags):
    tags = list(tags)
    for release in releases:
        if release.get("draft") or release.get("prerelease"):
            continue
        try:
            return release.get("tag_name"), selecionar(release, tags)
        except (RuntimeError, ValueError):
            continue
    raise RuntimeError("Nenhuma release publicada contém wheel compatível com este sistema.")


def main():
    try:
        url = os.environ.get("PASSE1_SPEC")
        tag = None
        if url:
            print("Instalando a especificação fornecida em PASSE1_SPEC.")
        else:
            from pip._vendor.packaging.tags import sys_tags
            req = Request(API, headers={"User-Agent": "passe1-installer", "Accept": "application/vnd.github+json"})
            with urlopen(req, timeout=30) as resposta:
                releases = json.load(resposta)
            if not isinstance(releases, list):
                raise ValueError("A lista de releases recebida é inválida.")
            tag, url = escolher_release(releases, sys_tags())
            print(f"Instalando a release compatível {tag}.")
        with tempfile.TemporaryDirectory(prefix="passe1-install-") as pasta:
            if tag:
                url = str(baixar_e_verificar(tag, url, pasta, shutil.which("cosign")))
            pipx = shutil.which("pipx")
            comando = [pipx, "install", "--force", url] if pipx else [sys.executable, "-m", "pip", "install", "--user", "--upgrade", url]
            subprocess.run(comando, check=True)
        print("Passe1 instalado. Execute: passe1 login")
        return 0
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"Não foi possível instalar: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
