"""passe1 doctor: confere instalação, conexão, conta e ambiente sem expor a chave."""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import httpx

import passe1
from terminal import seguro

OK, AVISO, ERRO = "ok", "aviso", "erro"
URL_ULTIMA_RELEASE = "https://api.github.com/repos/Passe-1/passe1-cli/releases/latest"
SALDO_BAIXO_CENTAVOS = 100


@dataclass
class Checagem:
    id: str
    status: str
    detalhe: str
    dica: str = ""


def _versao_tupla(texto: str) -> tuple[int, ...]:
    try:
        return tuple(int(p) for p in texto.lstrip("v").split("."))
    except ValueError:
        return ()


def _cliente(base: str | None, timeout: float = 5.0) -> httpx.Client:
    return httpx.Client(base_url=base or "", timeout=timeout, transport=passe1._transporte, follow_redirects=False)


def checar_versao() -> Checagem:
    atual = passe1.VERSAO
    try:
        with _cliente(None) as c:
            resposta = c.get(URL_ULTIMA_RELEASE)
        ultima = str(resposta.json().get("tag_name", "")) if resposta.status_code == 200 else ""
    except (httpx.HTTPError, ValueError, AttributeError):
        ultima = ""
    if not _versao_tupla(ultima):
        return Checagem("versao", OK, f"{atual} (não consegui consultar a última versão)")
    if _versao_tupla(ultima) > _versao_tupla(atual):
        return Checagem("versao", AVISO, f"{atual}; há a {ultima.lstrip('v')}", "Atualize: curl -fsSL https://passe.dehor.com.br/cli/install.sh | sh")
    if _versao_tupla(ultima) < _versao_tupla(atual):
        return Checagem("versao", OK, f"{atual} (mais nova que a última release, {ultima.lstrip('v')})")
    return Checagem("versao", OK, f"{atual} (a mais recente)")


def checar_motor() -> Checagem:
    nome = "opencode.exe" if os.name == "nt" else "opencode"
    binario = Path(__file__).resolve().parent / "passe1_engine" / "bin" / nome
    if not binario.is_file():
        return Checagem("motor", ERRO, "motor do agente não encontrado neste pacote", "Reinstale com o instalador do site (wheel da sua plataforma).")
    try:
        saida = subprocess.run([str(binario), "--version"], capture_output=True, text=True, timeout=10, check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return Checagem("motor", ERRO, "o motor existe mas não executa", "Reinstale com o instalador do site.")
    return Checagem("motor", OK, f"motor {saida.splitlines()[0] if saida else 'instalado'}")


def checar_conexao(base: str) -> tuple[Checagem, bool]:
    inicio = time.monotonic()
    try:
        with _cliente(base, 8.0) as c:
            resposta = c.get("/models")
    except httpx.HTTPError as exc:
        return Checagem("conexao", ERRO, f"sem resposta do gateway ({type(exc).__name__})", "Confira a internet, o proxy e a variável PASSE1_BASE_URL."), False
    ms = int((time.monotonic() - inicio) * 1000)
    if resposta.status_code >= 500:
        return Checagem("conexao", ERRO, f"gateway respondeu HTTP {resposta.status_code} em {ms} ms", "Veja o status em https://passe.dehor.com.br/status"), False
    aviso = AVISO if ms > 3000 else OK
    return Checagem("conexao", aviso, f"{passe1._origem(base)} em {ms} ms", "Resposta lenta: tente de novo ou veja o status." if aviso == AVISO else ""), True


def checar_chave(base: str, conectado: bool) -> tuple[Checagem, list | None]:
    chave = passe1._ler_chave(base)
    if chave is None:
        return Checagem("chave", ERRO, "nenhuma chave salva", "Rode: passe1 login"), None
    if not conectado:
        return Checagem("chave", AVISO, "chave salva (não validada: sem conexão)"), None
    try:
        with _cliente(base, 8.0) as c:
            resposta = c.get("/models", headers={"Authorization": f"Bearer {chave}"})
    except httpx.HTTPError:
        return Checagem("chave", AVISO, "chave salva (não consegui validar agora)"), None
    if resposta.status_code == 401:
        return Checagem("chave", ERRO, "o gateway recusou a chave", "Rode: passe1 login e escolha uma chave ativa."), None
    if resposta.status_code != 200:
        return Checagem("chave", AVISO, f"chave salva; validação deu HTTP {resposta.status_code}"), None
    try:
        modelos = [m for m in resposta.json().get("data", []) if isinstance(m, dict)]
    except (ValueError, AttributeError):
        modelos = []
    return Checagem("chave", OK, "chave válida"), modelos


def checar_saldo(base: str) -> Checagem:
    sessao = passe1._ler_sessao()
    if not sessao:
        return Checagem("saldo", AVISO, "sem login de conta: o saldo não aparece", "Rode: passe1 login (sem --key).")
    dados = passe1._consultar_conta(base, sessao, "/api/me/saldo")
    try:
        centavos = int(dados["saldo_centavos"])
    except (TypeError, KeyError, ValueError):
        return Checagem("saldo", AVISO, "não consegui ler o saldo agora", "Se a sessão expirou, rode: passe1 login")
    if centavos < SALDO_BAIXO_CENTAVOS:
        return Checagem("saldo", AVISO, f"{passe1._reais(centavos)}: saldo baixo", "Recarregue por Pix em https://passe.dehor.com.br/recarga")
    return Checagem("saldo", OK, passe1._reais(centavos))


def checar_modelo(modelos: list | None) -> Checagem:
    modelo = passe1._modelo_padrao()
    if modelos is None:
        return Checagem("modelo", OK, f"{modelo} (catálogo não consultado)")
    achado = next((m for m in modelos if m.get("id") == modelo), None)
    if achado is None:
        return Checagem("modelo", ERRO, f"{modelo} não está no catálogo", "Escolha outro: passe1 models e passe1 config model ID")
    if achado.get("tool_call") is not True and modelo != passe1.MODELO_PADRAO:
        return Checagem("modelo", AVISO, f"{modelo} existe, mas não declara suporte a ferramentas", "O agente precisa de um modelo com ferramentas: passe1 models")
    return Checagem("modelo", OK, modelo)


def checar_terminal(ambiente=None, tty=None, tamanho=None) -> Checagem:
    env = os.environ if ambiente is None else ambiente
    interativo = (sys.stdin.isatty() and sys.stdout.isatty()) if tty is None else tty
    colunas, linhas = tamanho or shutil.get_terminal_size((0, 0))
    term = env.get("TERM", "")
    locale = (env.get("LC_ALL") or env.get("LC_CTYPE") or env.get("LANG") or "").lower()
    partes = [f"{colunas}x{linhas}" if colunas else "tamanho desconhecido", f"TERM={term or 'vazio'}"]
    if not interativo:
        return Checagem("terminal", AVISO, "sem terminal interativo (saída redirecionada)", "A interface só abre em terminal; use passe1 agent \"tarefa\" em scripts.")
    problemas, dicas = [], []
    if term == "dumb" or not term and os.name != "nt":
        problemas.append("TERM não suporta a interface")
        dicas.append("Use um terminal moderno (TERM=xterm-256color).")
    if colunas and colunas < 60:
        problemas.append("janela estreita")
        dicas.append("Abra com ao menos 60 colunas.")
    if os.name != "nt" and locale and "utf" not in locale:
        problemas.append("locale sem UTF-8")
        dicas.append("Defina LANG=pt_BR.UTF-8.")
    if "NO_COLOR" in env:
        partes.append("NO_COLOR ativo")
    if problemas:
        return Checagem("terminal", AVISO, ", ".join(partes + problemas), " ".join(dicas))
    return Checagem("terminal", OK, ", ".join(partes))


def checar_colar_imagem(procurar=shutil.which, plataforma=None, windows=None) -> Checagem:
    plataforma = plataforma or sys.platform
    if plataforma == "darwin":
        ferramentas = ("osascript", "pngpaste")
    elif os.name == "nt" if windows is None else windows:
        return Checagem("clipboard", OK, "colar imagem via PowerShell")
    else:
        ferramentas = ("wl-paste", "xclip")
    achada = next((f for f in ferramentas if procurar(f)), None)
    if achada:
        return Checagem("clipboard", OK, f"colar imagem via {achada}")
    return Checagem("clipboard", AVISO, "sem ferramenta para colar imagem da área de transferência", f"Instale {ferramentas[0]} ou use /anexar CAMINHO.")


def checar_sandbox(plataforma=None, executavel=os.access) -> Checagem:
    if (plataforma or sys.platform) == "darwin" and executavel("/usr/bin/sandbox-exec", os.X_OK):
        return Checagem("sandbox", OK, "disponível (macOS Seatbelt): use agent --sandbox")
    return Checagem("sandbox", AVISO, "indisponível nesta plataforma: comandos aprovados rodam sem isolamento", "Revise cada comando antes de aprovar.")


def _perm_frouxa(caminho: Path) -> bool:
    return bool(caminho.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO))


def checar_permissoes(windows=None) -> Checagem:
    pasta = passe1._dir_config()
    if os.name == "nt" if windows is None else windows:
        return Checagem("permissoes", OK, f"{pasta} (permissões por ACL; use passe1 recover-credential se avisado)")
    if not pasta.exists():
        return Checagem("permissoes", OK, f"{pasta} ainda não existe (será criada no login)")
    frouxos = []
    for alvo in (pasta, pasta / "key", pasta / "session", pasta / "key-session"):
        try:
            if alvo.is_symlink() or (alvo.exists() and _perm_frouxa(alvo)):
                frouxos.append(alvo.name if alvo != pasta else str(pasta))
        except OSError:
            frouxos.append(alvo.name)
    if frouxos:
        return Checagem("permissoes", ERRO, "permissões abertas ou link em: " + ", ".join(frouxos), f"Rode: chmod 700 {pasta} && chmod 600 {pasta}/key {pasta}/session {pasta}/key-session")
    return Checagem("permissoes", OK, f"{pasta} (restrita ao seu usuário)")


def diagnosticar(base: str) -> list[Checagem]:
    versao = checar_versao()
    motor = checar_motor()
    conexao, conectado = checar_conexao(base)
    chave, modelos = checar_chave(base, conectado)
    saldo = checar_saldo(base) if conectado else Checagem("saldo", AVISO, "não consultado: sem conexão")
    return [versao, motor, conexao, chave, saldo, checar_modelo(modelos), checar_terminal(), checar_colar_imagem(), checar_sandbox(), checar_permissoes()]


def formatar(checagens: list[Checagem]) -> list[str]:
    marca = {OK: "ok   ", AVISO: "aviso", ERRO: "ERRO "}
    linhas = [f"Passe1 doctor (versão {passe1.VERSAO})"]
    for c in checagens:
        linhas.append(f"  [{marca[c.status]}] {c.id:<10} {c.detalhe}")
        if c.dica and c.status != OK:
            linhas.append(f"{'':>19}-> {c.dica}")
    contagem = {s: sum(1 for c in checagens if c.status == s) for s in (OK, AVISO, ERRO)}
    linhas.append(f"Resumo: {contagem[OK]} ok, {contagem[AVISO]} aviso(s), {contagem[ERRO]} erro(s).")
    return [seguro(linha) for linha in linhas]


def como_json(checagens: list[Checagem]) -> dict:
    return {"versao": passe1.VERSAO, "ok": not any(c.status == ERRO for c in checagens), "checagens": [asdict(c) for c in checagens]}
