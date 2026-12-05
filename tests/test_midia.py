"""Testes de imagem e vídeo (passe1 midia/imagem/video). Servidor falso, sem rede."""
from __future__ import annotations

import base64
import io
import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import midia
import passe1

CHAVE = passe1.PREFIXO_CHAVE + "teste-abc123"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32
CATALOGO = {"midia": [
    {"modelo": "img-a", "tipo": "image", "unidade": "imagem",
     "precos": [{"operacao": "generate", "resolucao": "1K", "brl": "0.2203"},
                {"operacao": "edit", "resolucao": "1K", "brl": "0.3000"},
                {"operacao": "generate", "resolucao": "2K", "brl": "0.4000"}]},
    {"modelo": "vid-a", "tipo": "video", "unidade": "segundo",
     "precos": [{"operacao": "generate", "resolucao": "720p", "brl": "0.1000"}]},
]}


@pytest.fixture(autouse=True)
def ambiente(tmp_path, monkeypatch):
    monkeypatch.setenv("PASSE1_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("PASSE1_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PASSE1_BASE_URL", "https://gw.teste/v1")
    monkeypatch.setenv("PASSE1_MIDIA_DIR", str(tmp_path / "saida"))
    monkeypatch.setattr(passe1, "_transporte", None)
    monkeypatch.setattr(midia.time, "sleep", lambda _s: None)
    yield tmp_path
    passe1._transporte = None


def servidor(extra=None, catalogo=CATALOGO):
    visto = []

    def handler(req: httpx.Request) -> httpx.Response:
        visto.append(req)
        if extra:
            r = extra(req)
            if r is not None:
                return r
        if req.url.path == "/api/recarga/precos":
            return httpx.Response(200, json=catalogo)
        if req.url.path == "/v1/images/generations":
            return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(PNG).decode()}]})
        return httpx.Response(404, json={"error": {"code": "nf", "message": "x"}})

    passe1._transporte = httpx.MockTransport(handler)
    return visto


def logar():
    passe1._guardar_chave(CHAVE)


def rodar(*args):
    return passe1.main(list(args))


def test_sem_login(capsys):
    servidor()
    assert rodar("imagem", "gato") == 1
    assert "passe1 login" in capsys.readouterr().out


def test_midia_lista_preco_vivo(capsys):
    logar()
    servidor()
    assert rodar("midia") == 0
    out = capsys.readouterr().out
    assert "img-a" in out and "R$ 0,2203" in out and "vid-a" in out and "por segundo" in out


def test_midia_catalogo_vazio(capsys):
    logar()
    servidor(catalogo={"midia": []})
    assert rodar("midia") == 0
    assert "Nenhum modelo" in capsys.readouterr().out


def test_imagem_gera_salva_e_mostra_preco_antes(capsys, ambiente):
    logar()
    visto = servidor()
    assert rodar("imagem", "um gato astronauta", "--sim") == 0
    out = capsys.readouterr().out
    assert out.index("R$ 0,2203") < out.index("Salvo:")
    arq = list((ambiente / "saida").glob("*.png"))
    assert len(arq) == 1 and arq[0].read_bytes() == PNG
    post = [r for r in visto if r.url.path == "/v1/images/generations"][0]
    corpo = json.loads(post.content)
    assert corpo["model"] == "img-a" and corpo["response_format"] == "b64_json" and corpo["resolution"] == "1K"
    assert post.headers["authorization"] == f"Bearer {CHAVE}"


def test_imagem_n_e_resolucao_multiplicam_preco(capsys):
    logar()
    servidor()
    assert rodar("imagem", "x", "-n", "2", "--resolucao", "2K", "--sim", "--json") == 0
    out = capsys.readouterr().out
    assert "R$ 0,8000" in out and '"custo_estimado_brl": "0.8000"' in out


def test_sem_confirmacao_nao_gasta(capsys, monkeypatch):
    logar()
    visto = servidor()
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    assert rodar("imagem", "x") == 1
    assert "--sim" in capsys.readouterr().out
    assert not [r for r in visto if r.url.path == "/v1/images/generations"]


class TTY(io.StringIO):
    def isatty(self):
        return True


@pytest.mark.parametrize("resp,ok", [("s\n", True), ("n\n", False), ("", False)])
def test_confirmacao_interativa(resp, ok, monkeypatch, capsys):
    logar()
    visto = servidor()
    monkeypatch.setattr(sys, "stdin", TTY(resp))
    assert (rodar("imagem", "x") == 0) is ok
    gerou = any(r.url.path == "/v1/images/generations" for r in visto)
    assert gerou is ok
    if not ok:
        assert "Nada foi cobrado" in capsys.readouterr().out


def test_ref_usa_edits_multipart_e_preco_de_edit(capsys, ambiente):
    logar()
    ref = ambiente / "ref.png"
    ref.write_bytes(PNG)

    def extra(req):
        if req.url.path == "/v1/images/edits":
            assert req.headers["content-type"].startswith("multipart/form-data")
            assert b'name="image"' in req.content and b"img-a" in req.content
            return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(PNG).decode()}]})

    visto = servidor(extra)
    assert rodar("imagem", "mude a cor", "--ref", str(ref), "--sim") == 0
    assert "R$ 0,3000" in capsys.readouterr().out
    assert any(r.url.path == "/v1/images/edits" for r in visto)


@pytest.mark.parametrize("conteudo,msg", [(None, "Não consegui ler"), (b"texto", "PNG, JPEG ou WebP"), (b"\x89PNG\r\n\x1a\n" + b"0" * (21 * 1024 * 1024), "20 MB")])
def test_ref_invalida(conteudo, msg, ambiente, capsys):
    logar()
    servidor()
    ref = ambiente / "r.png"
    if conteudo is not None:
        ref.write_bytes(conteudo)
    assert rodar("imagem", "x", "--ref", str(ref), "--sim") == 1
    assert msg in capsys.readouterr().out


@pytest.mark.parametrize("status,code,msg", [
    (402, "insufficient_paid_balance", "Saldo pago insuficiente"),
    (401, "invalid_api_key", "Chave desconhecida"),
    (400, "invalid_request", "prompt ruim"),
    (500, "", "HTTP 500"),
])
def test_erros_do_gateway(status, code, msg, capsys):
    logar()

    def extra(req):
        if req.url.path == "/v1/images/generations":
            corpo = {"error": {"code": code, "message": "prompt ruim"}} if status != 500 else {}
            return httpx.Response(status, json=corpo)

    servidor(extra)
    assert rodar("imagem", "x", "--sim") == 1
    assert msg in capsys.readouterr().out


def test_resposta_sem_imagem(capsys):
    logar()
    servidor(lambda r: httpx.Response(200, json={"data": []}) if r.url.path.endswith("generations") else None)
    assert rodar("imagem", "x", "--sim") == 1
    assert "nenhuma imagem" in capsys.readouterr().out


def test_timeout_orienta_conferir_saldo(capsys):
    logar()

    def extra(req):
        if req.url.path.endswith("generations"):
            raise httpx.ReadTimeout("t")

    servidor(extra)
    assert rodar("imagem", "x", "--sim") == 1
    assert "saldo" in capsys.readouterr().out


def test_catalogo_fora_do_ar(capsys):
    logar()
    servidor(lambda r: httpx.Response(503) if r.url.path.endswith("precos") else None)
    assert rodar("imagem", "x", "--sim") == 1
    assert "HTTP 503" in capsys.readouterr().out


def test_catalogo_rede_caiu(capsys):
    logar()

    def extra(req):
        if req.url.path.endswith("precos"):
            raise httpx.ConnectError("x")

    servidor(extra)
    assert rodar("midia") == 1
    assert "ConnectError" in capsys.readouterr().out


def test_modelo_ambiguo_e_desconhecido(capsys):
    logar()
    dois = {"midia": CATALOGO["midia"] + [{"modelo": "img-b", "tipo": "image", "precos": [{"operacao": "generate", "resolucao": "1K", "brl": "1"}]}]}
    servidor(catalogo=dois)
    assert rodar("imagem", "x", "--sim") == 1
    assert "--modelo" in capsys.readouterr().out
    assert rodar("imagem", "x", "--modelo", "nao-existe", "--sim") == 1
    assert "desconhecido" in capsys.readouterr().out
    assert rodar("imagem", "x", "--modelo", "img-b", "--sim") == 0


def test_sem_modelo_do_tipo(capsys):
    logar()
    servidor(catalogo={"midia": [CATALOGO["midia"][0]]})
    assert rodar("video", "x", "--sim") == 1
    assert "Nenhum modelo de vídeo" in capsys.readouterr().out


def test_preco_invalido_ou_resolucao_inexistente(capsys):
    logar()
    servidor()
    assert rodar("imagem", "x", "--resolucao", "8K", "--sim") == 1
    assert "não tem preço" in capsys.readouterr().out
    ruim = {"midia": [{"modelo": "m", "tipo": "image", "precos": [{"operacao": "generate", "resolucao": "1K", "brl": "abc"}]}]}
    servidor(catalogo=ruim)
    assert rodar("imagem", "x", "--sim") == 1
    assert midia.listar(ruim["midia"]) == []


def test_nao_sobrescreve_arquivo(ambiente):
    from datetime import datetime
    agora = datetime(2026, 1, 2, 3, 4, 5)
    a = midia.salvar(b"1", ambiente / "d", "Olá Mundo!", 1, "png", agora)
    b = midia.salvar(b"2", ambiente / "d", "Olá Mundo!", 1, "png", agora)
    assert a != b and a.read_bytes() == b"1" and b.read_bytes() == b"2"
    assert a.name == "20260102-030405-ola-mundo-1.png"
    assert midia.salvar(b"RIFFxxxxWEBPyy", ambiente / "d", "", 1, "png", agora).suffix == ".webp"
    assert midia.salvar(b"\xff\xd8\xffzz", ambiente / "d", "", 1, "png", agora).suffix == ".jpg"
    assert midia.salvar(b"RIFFxxxxWAVE", ambiente / "d", "", 1, "png", agora).suffix == ".png"


def test_salvar_sem_nome_livre(ambiente, monkeypatch):
    def sempre_existe(*a, **k):
        raise FileExistsError
    monkeypatch.setattr("builtins.open", sempre_existe)
    with pytest.raises(midia.ErroMidia):
        midia.salvar(b"x", ambiente / "z", "p", 1, "png")


def test_falha_ao_salvar_avisa_que_cobrou(capsys, ambiente):
    logar()
    servidor()
    (ambiente / "saida").write_text("arquivo no lugar da pasta")
    assert rodar("imagem", "x", "--sim") == 1
    assert "cobrada" in capsys.readouterr().out


class Term(io.StringIO):
    def isatty(self):
        return True


def test_previa_iterm_kitty_e_nenhum():
    p = Path("a.png")
    t = Term()
    assert midia.previa(p, PNG, t, {"TERM_PROGRAM": "iTerm.app"})
    assert t.getvalue().startswith("\033]1337;File=") and "inline=1" in t.getvalue()
    t = Term()
    assert midia.previa(p, PNG, t, {"KITTY_WINDOW_ID": "1"})
    assert t.getvalue().startswith("\033_Ga=T,f=100,m=0;")
    t = Term()
    assert midia.previa(p, PNG * 400, t, {"TERM": "xterm-kitty"})
    assert "m=1;" in t.getvalue() and t.getvalue().count("\033_G") > 1
    assert not midia.previa(p, b"\xff\xd8\xff", Term(), {"KITTY_WINDOW_ID": "1"})
    assert not midia.previa(p, PNG, Term(), {})
    assert not midia.previa(p, PNG, io.StringIO(), {"TERM_PROGRAM": "iTerm.app"})
    assert not midia.previa(p, b"0" * (midia.MAX_PREVIA + 1), Term(), {"TERM_PROGRAM": "iTerm.app"})


def _video(extra_status=None, criar=None):
    estados = iter(extra_status or [{"status": "queued", "progress": 0}, {"status": "running", "progress": 50}, {"status": "completed", "progress": 100}])

    def extra(req):
        if req.method == "POST" and req.url.path == "/v1/videos":
            return criar(req) if criar else httpx.Response(201, json={"id": "vid_1", "status": "queued"})
        if req.url.path == "/v1/videos/vid_1":
            return httpx.Response(200, json=next(estados))
        if req.url.path == "/v1/videos/vid_1/content":
            return httpx.Response(200, content=b"\x00\x00\x00\x18ftypmp42")
    return extra


def test_video_fluxo_completo(capsys, ambiente):
    logar()
    visto = servidor(_video())
    assert rodar("video", "onda", "--segundos", "5", "--sim") == 0
    out = capsys.readouterr().out
    assert "R$ 0,5000" in out and "50%" in out and "Salvo:" in out
    assert list((ambiente / "saida").glob("*.mp4"))
    assert json.loads([r for r in visto if r.method == "POST" and r.url.path == "/v1/videos"][0].content) == {"model": "vid-a", "prompt": "onda", "seconds": 5, "resolution": "720p"}


def test_video_com_ref_e_json(capsys, ambiente):
    logar()
    ref = ambiente / "r.png"
    ref.write_bytes(PNG)
    visto = servidor(_video())
    assert rodar("video", "x", "--ref", str(ref), "--sim", "--json") == 0
    assert b'name="input_reference"' in [r for r in visto if r.method == "POST" and r.url.path == "/v1/videos"][0].content
    assert json.loads(capsys.readouterr().out.splitlines()[-1])["custo_estimado_brl"] == "0.6000"


@pytest.mark.parametrize("estado,msg", [("failed", "Nada foi cobrado"), ("expired", "'expired'")])
def test_video_termina_mal(estado, msg, capsys):
    logar()
    servidor(_video([{"status": estado}]))
    assert rodar("video", "x", "--sim") == 1
    assert msg in capsys.readouterr().out


def test_video_criar_falha_e_id_ruim(capsys):
    logar()
    servidor(_video(criar=lambda r: httpx.Response(429, json={"error": {"message": "vídeos em andamento"}})))
    assert rodar("video", "x", "--sim") == 1
    assert "em andamento" in capsys.readouterr().out
    servidor(_video(criar=lambda r: httpx.Response(201, json={"id": "../x"})))
    assert rodar("video", "x", "--sim") == 1
    assert "inválido" in capsys.readouterr().out
    servidor(_video(criar=lambda r: httpx.Response(201, json={})))
    assert rodar("video", "x", "--sim") == 1
    assert "id do vídeo" in capsys.readouterr().out


def test_video_status_e_download_com_erro(capsys):
    logar()

    def extra(req):
        if req.url.path == "/v1/videos/vid_1":
            return httpx.Response(500)
        return _video()(req)

    servidor(extra)
    assert rodar("video", "x", "--sim") == 1
    assert "HTTP 500" in capsys.readouterr().out

    def extra2(req):
        if req.url.path.endswith("/content"):
            return httpx.Response(402, json={"error": {"code": "insufficient_paid_balance", "message": "x"}})
        return _video([{"status": "completed"}])(req)

    servidor(extra2)
    assert rodar("video", "x", "--sim") == 1
    assert "Saldo pago insuficiente" in capsys.readouterr().out


def test_video_rede_cai_em_cada_etapa(capsys):
    logar()
    for alvo in ("post", "status", "content"):
        def extra(req, alvo=alvo):
            if alvo == "post" and req.method == "POST" and req.url.path == "/v1/videos":
                raise httpx.ConnectError("x")
            if alvo == "status" and req.url.path == "/v1/videos/vid_1":
                raise httpx.ConnectError("x")
            if alvo == "content" and req.url.path.endswith("/content"):
                raise httpx.ReadTimeout("x")
            return _video([{"status": "completed"}])(req)

        servidor(extra)
        assert rodar("video", "x", "--sim") == 1
        assert alvo != "x" and capsys.readouterr().out.strip()


def test_video_estoura_espera(monkeypatch, capsys):
    logar()
    relogio = iter(range(0, 10_000, 400))
    chamadas = []

    original = midia.gerar_video

    def falso_gerar(*a, **k):
        return original(*a, **{**k, "relogio": lambda: next(relogio), "dormir": lambda s: chamadas.append(s)})

    monkeypatch.setattr(midia, "gerar_video", falso_gerar)
    servidor(_video([{"status": "running", "progress": 1}] * 50))
    assert rodar("video", "x", "--sim") == 1
    assert "15 minutos" in capsys.readouterr().out and chamadas


def test_models_esconde_midia_e_launcher_tambem(capsys):
    logar()
    dados = {"data": [{"id": "chat-a"}, {"id": "img-a", "type": "image"}, {"id": "vid-a", "type": "video"}]}
    servidor(lambda r: httpx.Response(200, json=dados) if r.url.path == "/v1/models" else None)
    assert rodar("models", "--json") == 0
    assert [m["id"] for m in json.loads(capsys.readouterr().out)] == ["chat-a"]
    from passe1_engine import launcher
    assert list(launcher._catalogo("https://gw.teste/v1", CHAVE, "chat-a")) == ["chat-a"]


def test_catalogo_hostil_e_filtrado(capsys):
    logar()
    sujo = {"midia": [
        {"modelo": "bom", "tipo": "image", "unidade": "\x1b[31mimagem", "precos": [
            {"operacao": "generate", "resolucao": "1K", "brl": "1"},
            {"operacao": "generate", "resolucao": "\x1b[2J", "brl": "1"}]},
        {"modelo": "\x1b]0;x\x07", "tipo": "image", "precos": []},
        {"modelo": 5, "tipo": "image"}, "lixo"]}
    servidor(catalogo=sujo)
    assert rodar("midia") == 0
    out = capsys.readouterr().out
    assert "\x1b" not in out and "bom" in out and "por unidade" in out
