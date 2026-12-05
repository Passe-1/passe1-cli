import json
import os
import stat
import sys

import httpx
import pytest

import diagnostico
import passe1

CHAVE = passe1.PREFIXO_CHAVE + "segredo-ficticio-xyz"
MODELOS = {"data": [{"id": "glm-5.3-flash", "tool_call": True}, {"id": "sem-tools"}]}


@pytest.fixture(autouse=True)
def ambiente(tmp_path, monkeypatch):
    monkeypatch.setenv("PASSE1_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("PASSE1_BASE_URL", "https://gateway.teste/v1")
    monkeypatch.delenv("PASSE1_MODEL", raising=False)
    monkeypatch.setattr(passe1, "_transporte", None)


def _gateway(monkeypatch, *, release="v0.9.0", chave_ok=True, saldo=1020, modelos=MODELOS, cai=False):
    def handler(request):
        if cai:
            raise httpx.ConnectError("sem rede")
        if request.url.host == "api.github.com":
            return httpx.Response(200, json={"tag_name": release})
        if request.url.path == "/api/me/saldo":
            return httpx.Response(200, json={"saldo_centavos": saldo})
        if request.url.path.endswith("/models"):
            if request.headers.get("authorization"):
                return httpx.Response(200 if chave_ok else 401, json=modelos)
            return httpx.Response(401, json={})
        raise AssertionError(request.url)
    monkeypatch.setattr(passe1, "_transporte", httpx.MockTransport(handler))


def _logar(chave=CHAVE):
    passe1._guardar_sessao("https://gateway.teste", "passe1_session", "tok")
    passe1._guardar_chave(chave)


def _por_id(checagens):
    return {c.id: c for c in checagens}


def test_tudo_certo_sai_zero_e_nao_imprime_a_chave(monkeypatch, capsys):
    _gateway(monkeypatch)
    _logar()
    monkeypatch.setattr(diagnostico, "checar_motor", lambda: diagnostico.Checagem("motor", diagnostico.OK, "motor 1.0"))
    assert passe1.main(["doctor"]) == 0
    saida = capsys.readouterr().out
    assert CHAVE not in saida and "segredo-ficticio" not in saida
    assert "chave      chave válida" in saida
    assert "R$ 10,20" in saida and "glm-5.3-flash" in saida
    assert "Resumo:" in saida and "0 erro(s)" in saida


def test_json_tem_checagens_e_nao_vaza_chave(monkeypatch, capsys):
    _gateway(monkeypatch)
    _logar()
    passe1.main(["doctor", "--json"])
    bruto = capsys.readouterr().out
    assert CHAVE not in bruto
    dados = json.loads(bruto)
    ids = [c["id"] for c in dados["checagens"]]
    assert ids == ["versao", "motor", "conexao", "chave", "saldo", "modelo", "terminal", "clipboard", "sandbox", "permissoes"]
    assert set(dados["checagens"][0]) == {"id", "status", "detalhe", "dica"}


def test_sem_login_e_erro_com_dica(monkeypatch, capsys):
    _gateway(monkeypatch)
    assert passe1.main(["doctor"]) == 1
    saida = capsys.readouterr().out
    assert "nenhuma chave salva" in saida and "passe1 login" in saida


def test_chave_recusada_e_erro(monkeypatch):
    _gateway(monkeypatch, chave_ok=False)
    _logar()
    c = diagnostico.checar_chave("https://gateway.teste/v1", True)[0]
    assert c.status == diagnostico.ERRO and "recusou" in c.detalhe


def test_gateway_fora_do_ar_nao_valida_chave(monkeypatch, capsys):
    _gateway(monkeypatch, cai=True)
    _logar()
    assert passe1.main(["doctor"]) == 1
    saida = capsys.readouterr().out
    assert "sem resposta do gateway (ConnectError)" in saida
    assert "não validada" in saida and "não consultado: sem conexão" in saida


def test_gateway_500_e_lento(monkeypatch):
    monkeypatch.setattr(passe1, "_transporte", httpx.MockTransport(lambda r: httpx.Response(503)))
    c, ok = diagnostico.checar_conexao("https://gateway.teste/v1")
    assert not ok and c.status == diagnostico.ERRO and "503" in c.detalhe
    relogio = iter([0.0, 5.0])
    monkeypatch.setattr(diagnostico.time, "monotonic", lambda: next(relogio))
    monkeypatch.setattr(passe1, "_transporte", httpx.MockTransport(lambda r: httpx.Response(401)))
    c, ok = diagnostico.checar_conexao("https://gateway.teste/v1")
    assert ok and c.status == diagnostico.AVISO and "5000 ms" in c.detalhe


def test_chave_com_validacao_inconclusiva(monkeypatch):
    _logar()
    monkeypatch.setattr(passe1, "_transporte", httpx.MockTransport(lambda r: httpx.Response(500)))
    assert "HTTP 500" in diagnostico.checar_chave("https://gateway.teste/v1", True)[0].detalhe

    def cai(_):
        raise httpx.ReadTimeout("lento")
    monkeypatch.setattr(passe1, "_transporte", httpx.MockTransport(cai))
    assert "não consegui validar" in diagnostico.checar_chave("https://gateway.teste/v1", True)[0].detalhe
    monkeypatch.setattr(passe1, "_transporte", httpx.MockTransport(lambda r: httpx.Response(200, content=b"x")))
    assert diagnostico.checar_chave("https://gateway.teste/v1", True)[1] == []


def test_saldo_baixo_sem_conta_e_ilegivel(monkeypatch):
    _gateway(monkeypatch, saldo=40)
    _logar()
    c = diagnostico.checar_saldo("https://gateway.teste/v1")
    assert c.status == diagnostico.AVISO and "R$ 0,40" in c.detalhe and "recarga" in c.dica
    monkeypatch.setattr(passe1, "_transporte", httpx.MockTransport(lambda r: httpx.Response(404)))
    assert "não consegui ler" in diagnostico.checar_saldo("https://gateway.teste/v1").detalhe
    (passe1._dir_config() / "session").unlink()
    assert "sem login de conta" in diagnostico.checar_saldo("https://gateway.teste/v1").detalhe


def test_modelo_padrao_no_catalogo_e_com_ferramentas(monkeypatch):
    modelos = MODELOS["data"]
    assert diagnostico.checar_modelo(None).status == diagnostico.OK
    assert diagnostico.checar_modelo(modelos).status == diagnostico.OK
    monkeypatch.setenv("PASSE1_MODEL", "sem-tools")
    assert diagnostico.checar_modelo(modelos).status == diagnostico.AVISO
    monkeypatch.setenv("PASSE1_MODEL", "fantasma")
    c = diagnostico.checar_modelo(modelos)
    assert c.status == diagnostico.ERRO and "passe1 models" in c.dica


def test_versao_de_desenvolvimento_nao_pede_atualizacao(monkeypatch):
    _gateway(monkeypatch, release="v0.1.0")
    c = diagnostico.checar_versao()
    assert c.status == diagnostico.OK and "mais nova" in c.detalhe


@pytest.mark.parametrize("ultima,status", [("v0.9.0", "ok"), ("v9.0.0", "aviso"), ("lixo", "ok")])
def test_versao_compara_com_a_ultima_release(monkeypatch, ultima, status):
    _gateway(monkeypatch, release=ultima)
    c = diagnostico.checar_versao()
    assert c.status == status
    if status == "aviso":
        assert "install.sh" in c.dica


def test_versao_sem_rede_nao_vira_erro(monkeypatch):
    _gateway(monkeypatch, cai=True)
    assert diagnostico.checar_versao().status == diagnostico.OK


def test_terminal_variantes():
    ok = diagnostico.checar_terminal({"TERM": "xterm-256color", "LANG": "pt_BR.UTF-8"}, True, (100, 30))
    assert ok.status == diagnostico.OK and "100x30" in ok.detalhe
    assert diagnostico.checar_terminal({}, False, (0, 0)).status == diagnostico.AVISO
    ruim = diagnostico.checar_terminal({"TERM": "dumb", "LANG": "C", "NO_COLOR": "1"}, True, (40, 20))
    assert ruim.status == diagnostico.AVISO
    assert "TERM" in ruim.detalhe and "estreita" in ruim.detalhe and "UTF-8" in ruim.detalhe and "NO_COLOR" in ruim.detalhe


def test_clipboard_com_e_sem_ferramenta(monkeypatch):
    assert diagnostico.checar_colar_imagem(lambda nome: "/bin/" + nome).status == diagnostico.OK
    monkeypatch.setattr(diagnostico.sys, "platform", "linux")
    monkeypatch.setattr(diagnostico.os, "name", "posix")
    assert diagnostico.checar_colar_imagem(lambda nome: None).status == diagnostico.AVISO
    assert "xclip" in diagnostico.checar_colar_imagem(lambda n: n == "xclip").detalhe
    monkeypatch.setattr(diagnostico.os, "name", "nt")
    assert diagnostico.checar_colar_imagem().status == diagnostico.OK


def test_sandbox_por_plataforma(monkeypatch):
    monkeypatch.setattr(diagnostico.sys, "platform", "darwin")
    monkeypatch.setattr(diagnostico.os, "access", lambda *a: True)
    assert diagnostico.checar_sandbox().status == diagnostico.OK
    monkeypatch.setattr(diagnostico.sys, "platform", "linux")
    assert diagnostico.checar_sandbox().status == diagnostico.AVISO


@pytest.mark.skipif(sys.platform == "win32", reason="modo POSIX")
def test_permissoes_da_pasta_de_config():
    pasta = passe1._dir_config()
    assert "ainda não existe" in diagnostico.checar_permissoes().detalhe
    _logar()
    assert diagnostico.checar_permissoes().status == diagnostico.OK
    os.chmod(pasta / "key", 0o644)
    c = diagnostico.checar_permissoes()
    assert c.status == diagnostico.ERRO and "key" in c.detalhe and "chmod 600" in c.dica
    os.chmod(pasta / "key", 0o600)
    os.chmod(pasta, 0o755)
    assert diagnostico.checar_permissoes().status == diagnostico.ERRO
    os.chmod(pasta, stat.S_IRWXU)


def test_permissoes_windows_nao_mede_modo(monkeypatch):
    monkeypatch.setattr(diagnostico.os, "name", "nt")
    assert diagnostico.checar_permissoes().status == diagnostico.OK


def test_motor_ausente_e_que_nao_executa(monkeypatch, tmp_path):
    monkeypatch.setattr(diagnostico, "__file__", str(tmp_path / "diagnostico.py"))
    assert diagnostico.checar_motor().status == diagnostico.ERRO
    binario = tmp_path / "passe1_engine" / "bin" / ("opencode.exe" if os.name == "nt" else "opencode")
    binario.parent.mkdir(parents=True)
    binario.write_text("#!/bin/sh\nexit 1\n")
    binario.chmod(0o755)
    assert "não executa" in diagnostico.checar_motor().detalhe
    binario.write_text("#!/bin/sh\necho 1.2.3\n")
    assert diagnostico.checar_motor().detalhe == "motor 1.2.3"


def test_formatar_remove_controles_do_terminal():
    saida = "\n".join(diagnostico.formatar([diagnostico.Checagem("x", diagnostico.AVISO, "ruim\x1b[2K", "dica")]))
    assert "\x1b" not in saida and "dica" in saida
