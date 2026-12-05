"""Executa comandos aprovados sem escrita e sem rede (macOS: Seatbelt; Linux: bubblewrap).

O perfil não limita a leitura de arquivos acessíveis ao usuário.
"""
from __future__ import annotations

import os
import platform
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

import processos

SEATBELT = "/usr/bin/sandbox-exec"
PERFIL_SEATBELT = "(version 1)(allow default)(deny network*)(deny file-write*)"
# Raiz somente leitura, /dev e /proc mínimos, sem rede, IPC, PID nem sessão de terminal
# compartilhados, e morre junto com o processo pai.
ARGS_BWRAP = (
    "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
    "--unshare-net", "--unshare-pid", "--unshare-ipc", "--unshare-uts",
    "--cap-drop", "ALL", "--new-session", "--die-with-parent",
)
# Abre o filtro seccomp no fd 3 (fora do isolamento) e entrega ao bwrap com --seccomp 3.
LANCADOR_BWRAP = 'bpf=$1; shift; exec "$@" 3<"$bpf"'
# (arquitetura de auditoria, número do syscall socket) das arquiteturas dos wheels Linux.
ARQUITETURAS = {"x86_64": (0xC000003E, 41), "amd64": (0xC000003E, 41), "aarch64": (0xC00000B7, 198), "arm64": (0xC00000B7, 198)}
AF_UNIX, AF_VSOCK = 1, 40
X32_FLAG = 0x40000000


def _montar(passos) -> bytes:
    """Mini montador BPF: passos são rótulos ("nome:") ou (op, k, rotulo_se_sim, rotulo_se_nao)."""
    codigos = {"ld": 0x20, "jeq": 0x15, "jge": 0x35, "ret": 0x06}
    posicao, instrucoes = {}, []
    for passo in passos:
        if isinstance(passo, str):
            posicao[passo[:-1]] = len(instrucoes)
        else:
            instrucoes.append(passo)
    saida = []
    for i, (op, k, sim, nao) in enumerate(instrucoes):
        jt = posicao[sim] - i - 1 if sim else 0
        jf = posicao[nao] - i - 1 if nao else 0
        if not (0 <= jt <= 255 and 0 <= jf <= 255):
            raise ValueError("salto BPF inválido")
        saida.append(struct.pack("<HBBI", codigos[op], jt, jf, k))
    return b"".join(saida)


def filtro_seccomp(maquina: str | None = None) -> bytes:
    """Programa BPF: nega socket(AF_UNIX) e socket(AF_VSOCK) com EPERM e mata outra ABI.

    A rede por IP já some com --unshare-net, mas sockets Unix por caminho (docker.sock,
    ssh-agent) continuam alcançáveis em disco somente leitura; o Seatbelt do macOS os bloqueia
    e aqui o seccomp faz o mesmo.
    """
    arq, nr_socket = ARQUITETURAS[(maquina or platform.machine()).lower()]
    permite, erro, mata = 0x7FFF0000, 0x00050000 | 1, 0x80000000  # ALLOW, ERRNO(EPERM), KILL_PROCESS
    passos = [("ld", 4, None, None), ("jeq", arq, "arq", "mata"), "arq:", ("ld", 0, None, None)]
    if arq == 0xC000003E:  # x86_64: a ABI x32 reaproveita a numeração com um bit extra
        passos += [("jge", X32_FLAG, "mata", "x32"), "x32:"]
    passos += [
        ("jeq", nr_socket, "socket", "permite"), "socket:", ("ld", 16, None, None),
        ("jeq", AF_UNIX, "nega", "vsock"), "vsock:", ("jeq", AF_VSOCK, "nega", "permite"),
        "permite:", ("ret", permite, None, None), "nega:", ("ret", erro, None, None), "mata:", ("ret", mata, None, None),
    ]
    return _montar(passos)


def _bwrap_funciona(caminho: str) -> bool:
    """Alguns Linux (ex.: Ubuntu 24.04) bloqueiam o namespace de usuário: testa de verdade."""
    try:
        return subprocess.run([caminho, *ARGS_BWRAP, "--", "/bin/true"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def backend() -> tuple[str | None, str]:
    """(caminho do executável ou None, motivo legível quando indisponível)."""
    if sys.platform == "darwin":
        if os.access(SEATBELT, os.X_OK):
            return SEATBELT, ""
        return None, "sandbox-exec não encontrado no macOS."
    if sys.platform.startswith("linux"):
        if platform.machine().lower() not in ARQUITETURAS:
            return None, f"arquitetura {platform.machine()} sem filtro de sockets; use x86_64 ou aarch64."
        caminho = shutil.which("bwrap")
        if not caminho:
            return None, "instale o bubblewrap (bwrap): sudo apt install bubblewrap"
        if not _bwrap_funciona(caminho):
            return None, "o bubblewrap não conseguiu criar o isolamento (namespaces de usuário bloqueados; no Ubuntu 24.04: sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0)."
        return caminho, ""
    return None, "isolamento de comandos disponível só no macOS e no Linux."


def prefixo(ferramenta: str, bpf: str | None = None) -> list[str]:
    """Argv que antecede `shell argumentos` para rodar o comando isolado (no Linux, `bpf` é o filtro seccomp)."""
    if sys.platform == "darwin":
        return [ferramenta, "-p", PERFIL_SEATBELT]
    if not bpf:
        raise ValueError("O isolamento no Linux exige o arquivo do filtro seccomp.")
    return ["/bin/sh", "-c", LANCADOR_BWRAP, "sh", bpf, ferramenta, *ARGS_BWRAP, "--seccomp", "3", "--"]


def comando_isolado(ferramenta: str, shell: str, argumentos: list[str], bpf: str | None = None) -> list[str]:
    return [*prefixo(ferramenta, bpf), shell, *argumentos]


def gravar_filtro(pasta: Path, nome: str | None = None) -> str:
    """Grava o filtro seccomp em arquivo privado (0600) dentro de `pasta`; com `nome`, troca de forma atômica."""
    pasta.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporario = tempfile.mkstemp(prefix="seccomp-", suffix=".bpf", dir=pasta)
    with os.fdopen(fd, "wb") as arquivo:
        arquivo.write(filtro_seccomp())
    if not nome:
        return temporario
    destino = os.path.join(pasta, nome)
    os.replace(temporario, destino)
    return destino


def prefixo_do_ambiente(pasta: Path) -> list[str] | None:
    """Prefixo pronto para a plataforma atual, ou None se não houver isolamento."""
    ferramenta, _ = backend()
    if ferramenta is None:
        return None
    return prefixo(ferramenta, gravar_filtro(pasta, "seccomp.bpf") if sys.platform != "darwin" else None)


def executar(comando: str, raiz: Path, timeout: float = 120, limite: int = 30000):
    """Retorna (código, saída, expirou); falha fechada sem sandbox compatível."""
    ferramenta, motivo = backend()
    if ferramenta is None:
        raise RuntimeError(f"Sandbox de comandos indisponível: {motivo}")
    projeto = Path(raiz).resolve(strict=True)
    if not projeto.is_dir() or projeto == Path(projeto.anchor):
        raise ValueError("Diretório do projeto inválido para o sandbox.")
    with tempfile.TemporaryDirectory(prefix="passe1-sandbox-") as pasta:
        bpf = gravar_filtro(Path(pasta)) if sys.platform != "darwin" else None
        return processos.executar(comando_isolado(ferramenta, "/bin/sh", ["-c", comando], bpf), projeto, timeout, limite)


if __name__ == "__main__":
    # Uso pelos testes do motor: python sandbox.py --prefixo PASTA -> JSON do prefixo (saída 3 sem isolamento).
    if len(sys.argv) == 3 and sys.argv[1] == "--prefixo":
        import json
        resultado = prefixo_do_ambiente(Path(sys.argv[2]))
        if resultado is None:
            raise SystemExit(3)
        print(json.dumps(resultado))
    else:
        raise SystemExit("uso: sandbox.py --prefixo PASTA")
