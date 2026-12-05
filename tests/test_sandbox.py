"""O comando aprovado permanece dentro dos limites declarados do sandbox."""
import importlib.util
import os
import shlex
import socket
import subprocess
import sys
import tempfile
import time

import pytest


def _sandbox():
    assert importlib.util.find_spec("sandbox") is not None, "sandbox ainda não implementado"
    import sandbox
    return sandbox


def _com_isolamento():
    return sys.platform in {"darwin", "linux"} and _sandbox().backend()[0] is not None


def test_plataforma_nao_suportada_recusa_sem_executar(tmp_path, monkeypatch):
    sandbox = _sandbox()
    monkeypatch.setattr(sandbox.sys, "platform", "win32")
    with pytest.raises(RuntimeError, match="(?i)sandbox"):
        sandbox.executar("touch executou", tmp_path)
    assert not (tmp_path / "executou").exists()


@pytest.mark.skipif(not _com_isolamento(), reason="precisa de sandbox-exec (macOS) ou bubblewrap funcional (Linux)")
def test_proibe_escrita_no_projeto_fora_e_em_hardlink(tmp_path):
    sandbox = _sandbox()
    projeto = tmp_path / 'projeto "com aspas"'
    projeto.mkdir()
    fora = tmp_path / "fora"
    fora.mkdir()
    alvo = fora / "arquivo"
    alvo.write_text("intacto")
    os.link(alvo, projeto / "hardlink")
    (projeto / "atalho").symlink_to(fora, target_is_directory=True)
    code, _, timeout = sandbox.executar("printf dentro > dentro", projeto)
    assert code != 0 and not timeout and not (projeto / "dentro").exists()
    for caminho in (str(alvo), "atalho/arquivo", "hardlink"):
        code, _, timeout = sandbox.executar(f"printf alterado > {shlex.quote(caminho)}", projeto)
        assert code != 0 and not timeout and alvo.read_text() == "intacto"


@pytest.mark.skipif(not _com_isolamento(), reason="precisa de sandbox-exec (macOS) ou bubblewrap funcional (Linux)")
def test_bloqueia_rede_mesmo_local(tmp_path):
    sandbox = _sandbox()
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        cmd = f"{shlex.quote(sys.executable)} -c 'import socket; socket.create_connection((\"127.0.0.1\", {port}), 1)'"
        code, _, timeout = sandbox.executar(cmd, tmp_path)
    assert code != 0 and not timeout


@pytest.mark.skipif(not _com_isolamento(), reason="precisa de sandbox-exec (macOS) ou bubblewrap funcional (Linux)")
def test_timeout_encerra_grupo_incluindo_processo_em_background(tmp_path):
    sandbox = _sandbox()
    code, output, timeout = sandbox.executar("sleep 13.37 & wait", tmp_path, timeout=0.3)
    assert timeout and code is None
    time.sleep(0.2)
    # o pid dentro do namespace do bwrap não vale fora dele: procura pela duração única
    ps = subprocess.run(["/bin/ps", "-eo", "stat=,args="], capture_output=True, text=True, check=False)
    vivos = [l for l in ps.stdout.splitlines() if "sleep 13.37" in l and not l.split()[0].startswith("Z")]
    assert not vivos


@pytest.mark.skipif(not _com_isolamento(), reason="precisa de sandbox-exec (macOS) ou bubblewrap funcional (Linux)")
def test_saida_grande_nao_grava_arquivo_temporario_sem_limite(tmp_path):
    sandbox = _sandbox()
    code, output, timeout = sandbox.executar("ulimit -f 8; set -e; head -c 1048576 /dev/zero; printf final", tmp_path, limite=64)
    assert code == 0 and not timeout
    assert len(output) < 100 and "truncad" in output.lower()


@pytest.mark.skipif(not _com_isolamento(), reason="precisa de sandbox-exec (macOS) ou bubblewrap funcional (Linux)")
def test_saida_e_codigo_sao_retornados_e_limitados(tmp_path):
    sandbox = _sandbox()
    code, output, timeout = sandbox.executar("printf 123456789; exit 7", tmp_path, limite=4)
    assert code == 7 and output.startswith("1234") and "truncad" in output.lower() and not timeout


@pytest.mark.skipif(not _com_isolamento(), reason="precisa de sandbox-exec (macOS) ou bubblewrap funcional (Linux)")
def test_bloqueia_conexao_por_socket_unix(tmp_path):
    sandbox = _sandbox()
    with tempfile.TemporaryDirectory(dir="/tmp") as pasta, socket.socket(socket.AF_UNIX) as listener:
        caminho = pasta + "/rede.sock"
        listener.bind(caminho)
        listener.listen()
        programa = f"import socket; s=socket.socket(socket.AF_UNIX); s.connect({caminho!r})"
        cmd = f"{shlex.quote(sys.executable)} -c {shlex.quote(programa)}"
        code, _, timeout = sandbox.executar(cmd, tmp_path)
    assert code != 0 and not timeout


@pytest.mark.skipif(not _com_isolamento(), reason="precisa de sandbox-exec (macOS) ou bubblewrap funcional (Linux)")
def test_fim_normal_encerra_processo_em_background(tmp_path):
    sandbox = _sandbox()
    code, output, timeout = sandbox.executar("sleep 13.37 & echo ok", tmp_path, timeout=2)
    assert code == 0 and not timeout
    time.sleep(0.2)
    # o pid dentro do namespace do bwrap não vale fora dele: procura pela duração única
    ps = subprocess.run(["/bin/ps", "-eo", "stat=,args="], capture_output=True, text=True, check=False)
    vivos = [l for l in ps.stdout.splitlines() if "sleep 13.37" in l and not l.split()[0].startswith("Z")]
    assert not vivos


@pytest.mark.skipif(not _com_isolamento(), reason="precisa de sandbox-exec (macOS) ou bubblewrap funcional (Linux)")
def test_saida_de_filho_desacoplado_nao_prende_drenagem(tmp_path):
    sandbox = _sandbox()
    programa = (
        "import os,time; os.setsid(); print(os.getpid(),flush=True); "
        "fim=time.monotonic()+1.8; "
        "exec('while time.monotonic()<fim:\\n os.write(1,b\\\"x\\\")\\n time.sleep(0.001)')"
    )
    comando = f"{shlex.quote(sys.executable)} -c {shlex.quote(programa)} & sleep 0.2"
    inicio = time.monotonic()
    code, output, timeout = sandbox.executar(comando, tmp_path, timeout=0.6, limite=64)
    duracao = time.monotonic() - inicio
    assert code == 0 and not timeout
    assert output.strip() and duracao < 1.4


def _linux(monkeypatch, sandbox, encontrado, funciona=True):
    monkeypatch.setattr(sandbox.sys, "platform", "linux")
    monkeypatch.setattr(sandbox.shutil, "which", lambda nome: encontrado)
    monkeypatch.setattr(sandbox, "_bwrap_funciona", lambda caminho: funciona)


def test_linux_sem_bwrap_explica_como_instalar(monkeypatch):
    sandbox = _sandbox()
    _linux(monkeypatch, sandbox, None)
    caminho, motivo = sandbox.backend()
    assert caminho is None and "bubblewrap" in motivo and "apt install" in motivo


def test_linux_com_namespaces_bloqueados_explica_o_sysctl(monkeypatch):
    sandbox = _sandbox()
    _linux(monkeypatch, sandbox, "/usr/bin/bwrap", funciona=False)
    caminho, motivo = sandbox.backend()
    assert caminho is None and "apparmor_restrict_unprivileged_userns" in motivo


def test_linux_com_bwrap_funcional_devolve_o_caminho(monkeypatch):
    sandbox = _sandbox()
    _linux(monkeypatch, sandbox, "/usr/bin/bwrap")
    assert sandbox.backend() == ("/usr/bin/bwrap", "")


def test_plataforma_sem_isolamento_e_macos_sem_ferramenta(monkeypatch):
    sandbox = _sandbox()
    monkeypatch.setattr(sandbox.sys, "platform", "win32")
    assert sandbox.backend()[0] is None and "macOS e no Linux" in sandbox.backend()[1]
    monkeypatch.setattr(sandbox.sys, "platform", "darwin")
    monkeypatch.setattr(sandbox.os, "access", lambda *a: False)
    assert sandbox.backend()[0] is None and "sandbox-exec" in sandbox.backend()[1]


def test_comando_isolado_por_plataforma(monkeypatch):
    sandbox = _sandbox()
    monkeypatch.setattr(sandbox.sys, "platform", "darwin")
    assert sandbox.comando_isolado("/usr/bin/sandbox-exec", "/bin/sh", ["-c", "ls"]) == ["/usr/bin/sandbox-exec", "-p", sandbox.PERFIL_SEATBELT, "/bin/sh", "-c", "ls"]
    monkeypatch.setattr(sandbox.sys, "platform", "linux")
    cmd = sandbox.comando_isolado("/usr/bin/bwrap", "/bin/sh", ["-c", "ls"], "/x/f.bpf")
    assert cmd[:5] == ["/bin/sh", "-c", sandbox.LANCADOR_BWRAP, "sh", "/x/f.bpf"] and cmd[5] == "/usr/bin/bwrap"
    assert cmd[-3:] == ["/bin/sh", "-c", "ls"] and cmd[cmd.index("--seccomp") + 1] == "3"
    for obrigatorio in ("--ro-bind", "--unshare-net", "--die-with-parent", "--new-session", "--cap-drop"):
        assert obrigatorio in cmd
    assert cmd[cmd.index("--ro-bind") + 1:cmd.index("--ro-bind") + 3] == ["/", "/"]
    with pytest.raises(ValueError, match="seccomp"):
        sandbox.comando_isolado("/usr/bin/bwrap", "/bin/sh", ["-c", "ls"])


def test_bwrap_funciona_testa_de_verdade(monkeypatch):
    sandbox = _sandbox()
    monkeypatch.setattr(sandbox.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0))
    assert sandbox._bwrap_funciona("/x/bwrap") is True
    monkeypatch.setattr(sandbox.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1))
    assert sandbox._bwrap_funciona("/x/bwrap") is False

    def quebra(*a, **k):
        raise OSError("sem executavel")
    monkeypatch.setattr(sandbox.subprocess, "run", quebra)
    assert sandbox._bwrap_funciona("/x/bwrap") is False


def _rodar_bpf(programa, arch, nr, arg0):
    """Interpretador mínimo de BPF clássico: devolve o retorno do filtro para um syscall."""
    import struct
    instrucoes = [struct.unpack("<HBBI", programa[i:i + 8]) for i in range(0, len(programa), 8)]
    a, pc = 0, 0
    dados = {0: nr, 4: arch, 16: arg0}
    for _ in range(64):
        codigo, jt, jf, k = instrucoes[pc]
        pc += 1
        if codigo == 0x20:
            a = dados[k]
        elif codigo == 0x15:
            pc += jt if a == k else jf
        elif codigo == 0x35:
            pc += jt if a >= k else jf
        elif codigo == 0x06:
            return k
        else:
            raise AssertionError(codigo)
    raise AssertionError("loop")


@pytest.mark.parametrize("maquina,arq,nr", [("x86_64", 0xC000003E, 41), ("aarch64", 0xC00000B7, 198)])
def test_filtro_seccomp_nega_so_socket_unix_e_vsock(maquina, arq, nr):
    sandbox = _sandbox()
    programa = sandbox.filtro_seccomp(maquina)
    EPERM, PERMITE, MATA = 0x00050001, 0x7FFF0000, 0x80000000
    assert _rodar_bpf(programa, arq, nr, 1) == EPERM       # AF_UNIX
    assert _rodar_bpf(programa, arq, nr, 40) == EPERM      # AF_VSOCK
    assert _rodar_bpf(programa, arq, nr, 2) == PERMITE     # AF_INET (já sem rede pelo namespace)
    assert _rodar_bpf(programa, arq, nr, 10) == PERMITE    # AF_INET6
    assert _rodar_bpf(programa, arq, nr + 1, 1) == PERMITE  # outro syscall
    assert _rodar_bpf(programa, 0x40000003, nr, 1) == MATA  # i386/ABI diferente
    if maquina == "x86_64":
        assert _rodar_bpf(programa, arq, 0x40000000 | nr, 1) == MATA  # x32


def test_filtro_seccomp_recusa_arquitetura_desconhecida():
    with pytest.raises(KeyError):
        _sandbox().filtro_seccomp("riscv64")


def test_linux_em_arquitetura_sem_filtro_fica_indisponivel(monkeypatch):
    sandbox = _sandbox()
    monkeypatch.setattr(sandbox.sys, "platform", "linux")
    monkeypatch.setattr(sandbox.platform, "machine", lambda: "riscv64")
    caminho, motivo = sandbox.backend()
    assert caminho is None and "riscv64" in motivo


def test_gravar_filtro_cria_arquivo_privado(tmp_path):
    sandbox = _sandbox()
    caminho = sandbox.gravar_filtro(tmp_path / "novo")
    assert os.stat(caminho).st_mode & 0o077 == 0 and open(caminho, "rb").read() == sandbox.filtro_seccomp()


def _linux_com_bwrap():
    if not sys.platform.startswith("linux"):
        return False
    return _sandbox().backend()[0] is not None


@pytest.mark.skipif(not _linux_com_bwrap(), reason="precisa de Linux com bubblewrap funcional")
def test_linux_real_bloqueia_escrita_e_rede_mas_deixa_ler(tmp_path):
    sandbox = _sandbox()
    projeto = tmp_path / "projeto"
    projeto.mkdir()
    (projeto / "leitura.txt").write_text("conteudo")
    code, saida, expirou = sandbox.executar("cat leitura.txt", projeto)
    assert code == 0 and "conteudo" in saida and not expirou
    for escrita in ("printf x > novo", "printf x > leitura.txt", "printf x > /tmp/passe1-sandbox-fora", "rm leitura.txt"):
        code, _, _ = sandbox.executar(escrita, projeto)
        assert code != 0, escrita
    assert (projeto / "leitura.txt").read_text() == "conteudo" and not (projeto / "novo").exists()
    assert not os.path.exists("/tmp/passe1-sandbox-fora")
    with socket.socket() as ouvinte:
        ouvinte.bind(("127.0.0.1", 0))
        ouvinte.listen()
        porta = ouvinte.getsockname()[1]
        code, _, _ = sandbox.executar(f"python3 -c \"import socket; socket.create_connection(('127.0.0.1', {porta}), 2)\"", projeto)
        assert code != 0


@pytest.mark.skipif(not _linux_com_bwrap(), reason="precisa de Linux com bubblewrap funcional")
def test_linux_real_mata_filhos_no_timeout_e_nao_ve_processos_do_host(tmp_path):
    sandbox = _sandbox()
    code, saida, expirou = sandbox.executar("sleep 13.37 & wait", tmp_path, timeout=0.5)
    assert expirou
    code, saida, _ = sandbox.executar("ls /proc | grep -c '^[0-9]'", tmp_path)
    assert code == 0 and int(saida.strip()) < 20  # namespace de PID próprio


def test_prefixo_do_ambiente_sem_isolamento_e_no_linux(tmp_path, monkeypatch):
    sandbox = _sandbox()
    monkeypatch.setattr(sandbox, "backend", lambda: (None, "x"))
    assert sandbox.prefixo_do_ambiente(tmp_path) is None
    monkeypatch.setattr(sandbox.sys, "platform", "linux")
    monkeypatch.setattr(sandbox, "backend", lambda: ("/usr/bin/bwrap", ""))
    monkeypatch.setattr(sandbox.platform, "machine", lambda: "aarch64")
    prefixo = sandbox.prefixo_do_ambiente(tmp_path / "sbx")
    assert prefixo[5] == "/usr/bin/bwrap" and prefixo[-1] == "--"
    arquivo = prefixo[4]
    assert arquivo == str(tmp_path / "sbx" / "seccomp.bpf") and open(arquivo, "rb").read() == sandbox.filtro_seccomp()
    assert sandbox.prefixo_do_ambiente(tmp_path / "sbx")[4] == arquivo  # troca atômica, sem acumular arquivos
    assert len(list((tmp_path / "sbx").iterdir())) == 1


def test_prefixo_do_macos_nao_usa_arquivo(tmp_path, monkeypatch):
    sandbox = _sandbox()
    monkeypatch.setattr(sandbox.sys, "platform", "darwin")
    monkeypatch.setattr(sandbox, "backend", lambda: ("/usr/bin/sandbox-exec", ""))
    assert sandbox.prefixo_do_ambiente(tmp_path) == ["/usr/bin/sandbox-exec", "-p", sandbox.PERFIL_SEATBELT]
    assert not list(tmp_path.iterdir())


def test_cli_do_sandbox_imprime_prefixo_em_json_ou_sai_com_3(tmp_path):
    import json
    raiz = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    r = subprocess.run([sys.executable, os.path.join(raiz, "sandbox.py"), "--prefixo", str(tmp_path)], capture_output=True, text=True)
    assert r.returncode in (0, 3)
    if r.returncode == 0:
        assert isinstance(json.loads(r.stdout), list)
    r = subprocess.run([sys.executable, os.path.join(raiz, "sandbox.py")], capture_output=True, text=True)
    assert r.returncode != 0 and "uso:" in r.stderr
