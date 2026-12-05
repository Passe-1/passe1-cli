import asyncio
import json
import time
from unittest.mock import patch

import httpx
import pytest

import passe1
from passe1_engine import tui


@pytest.fixture(autouse=True)
def ambiente(tmp_path, monkeypatch):
    monkeypatch.setenv("PASSE1_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("PASSE1_BASE_URL", "https://gateway.teste/v1")
    monkeypatch.setattr(passe1, "_transporte", None)
    passe1._guardar_sessao("https://gateway.teste", "passe1_session", "token")


def _gateway(monkeypatch, uso=None, saldo=None, caminhos=None, desde_eco=True):
    def handler(request):
        if caminhos is not None:
            caminhos.append((request.url.path, dict(request.url.params)))
        if request.url.path == "/api/me/saldo":
            return saldo() if callable(saldo) else httpx.Response(200, json=saldo or {"saldo_centavos": 1020, "bonus_centavos": 100})
        corpo = dict(uso if uso is not None else {})
        if "desde" in request.url.params and desde_eco:
            corpo["desde"] = float(request.url.params["desde"])
        elif "desde" not in corpo:
            corpo["desde"] = 1.0
        return httpx.Response(200, json=corpo)
    monkeypatch.setattr(passe1, "_transporte", httpx.MockTransport(handler))


USO = {
    "resumo": {"requests": 3, "tokens_entrada": 12000, "tokens_saida": 800, "custo_centavos": 345},
    "por_modelo": [{"modelo": "m-a", "requests": 3, "tokens_entrada": 12000, "tokens_saida": 800, "custo_centavos": 345}],
}


def test_usage_mostra_total_saldo_e_modelos_em_reais(monkeypatch, capsys):
    _gateway(monkeypatch, uso=USO)
    assert passe1.main(["usage", "--dias", "30"]) == 0
    saida = capsys.readouterr().out
    assert "Últimos 30 dias: 3 chamadas, 12.000 tokens de entrada, 800 de saída, R$ 3,45." in saida
    assert "Saldo: R$ 10,20 (bônus R$ 1,00)" in saida
    assert "m-a: 3 chamadas" in saida


def test_usage_sem_resumo_soma_os_modelos(monkeypatch, capsys):
    uso = {"por_modelo": [
        {"modelo": "a", "requests": 1, "tokens_entrada": 10, "tokens_saida": 5, "custo_centavos": 100},
        {"modelo": "b", "requests": 2, "tokens_entrada": 20, "tokens_saida": 5, "custo_centavos": None},
    ]}
    _gateway(monkeypatch, uso=uso)
    assert passe1.main(["usage"]) == 0
    assert "3 chamadas, 30 tokens de entrada, 10 de saída, R$ 1,00" in capsys.readouterr().out


def test_usage_sem_custo_medido_nao_inventa_valor(monkeypatch, capsys):
    uso = {"resumo": {"requests": 2, "tokens_entrada": 1, "tokens_saida": 1}, "por_modelo": [
        {"modelo": "a", "requests": 2, "tokens_entrada": 1, "tokens_saida": 1, "custo_centavos": None}]}
    _gateway(monkeypatch, uso=uso)
    passe1.main(["usage"])
    assert "custo não medido" in capsys.readouterr().out


def test_usage_json_mantem_resposta_do_gateway(monkeypatch, capsys):
    _gateway(monkeypatch, uso=USO)
    assert passe1.main(["usage", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["resumo"]["custo_centavos"] == 345


def test_usage_sem_saldo_avisa_sem_falhar(monkeypatch, capsys):
    _gateway(monkeypatch, uso=USO, saldo=lambda: httpx.Response(500))
    assert passe1.main(["usage"]) == 0
    assert "Saldo: indisponível" in capsys.readouterr().out


def test_usage_sem_uso_no_periodo(monkeypatch, capsys):
    _gateway(monkeypatch, uso={"por_modelo": []})
    assert passe1.main(["usage"]) == 0
    assert "Nenhum uso no período." in capsys.readouterr().out


def test_usage_http_erro_e_sem_login(monkeypatch, capsys):
    monkeypatch.setattr(passe1, "_transporte", httpx.MockTransport(lambda _: httpx.Response(503)))
    assert passe1.main(["usage"]) == 1
    assert "HTTP 503" in capsys.readouterr().out
    (passe1._dir_config() / "session").unlink()
    assert passe1.main(["usage"]) == 1
    assert "passe1 login" in capsys.readouterr().out


def test_uso_sessao_consulta_desde_o_inicio_e_formata_reais(monkeypatch):
    chamadas = []
    _gateway(monkeypatch, uso=USO, caminhos=chamadas)
    inicio = (time.time() - 300) * 1000
    linhas = passe1.uso_sessao("https://gateway.teste/v1", inicio, 5000, 700)
    texto = "\n".join(linhas)
    assert "Conversa inteira: 5.000 tokens de entrada, 700 de saída." in texto
    assert "Custo desde que você abriu o Passe1: 3 chamadas" in texto and "R$ 3,45" in texto
    assert "Últimos 7 dias:" in texto and "Saldo: R$ 10,20" in texto
    assert chamadas[0][1]["dias"] == "1" and abs(float(chamadas[0][1]["desde"]) - inicio / 1000) < 0.01


def test_uso_sessao_gateway_antigo_nao_mostra_custo_errado(monkeypatch):
    _gateway(monkeypatch, uso=USO, desde_eco=False)
    texto = "\n".join(passe1.uso_sessao("https://gateway.teste/v1", time.time() * 1000, 1, 1))
    assert "Custo em R$ desta sessão: indisponível agora." in texto
    assert "R$ 3,45" in texto  # os 7 dias continuam certos


def test_uso_sessao_sem_inicio_valido_e_sem_conta(monkeypatch):
    _gateway(monkeypatch, uso=USO)
    texto = "\n".join(passe1.uso_sessao("https://gateway.teste/v1", None, 1, 1))
    assert "Custo desde" not in texto and "Últimos 7 dias" in texto
    (passe1._dir_config() / "session").unlink()
    sem = passe1.uso_sessao("https://gateway.teste/v1", 0, 1, 2)
    assert len(sem) == 2 and "passe1 login" in sem[1]


def test_uso_sessao_gateway_fora_do_ar(monkeypatch):
    def cai(_):
        raise httpx.ConnectError("sem rede")
    monkeypatch.setattr(passe1, "_transporte", httpx.MockTransport(cai))
    texto = "\n".join(passe1.uso_sessao("https://gateway.teste/v1", time.time() * 1000, 1, 1))
    assert "indisponível agora" in texto and "Saldo: indisponível" in texto


def _interface():
    cliente = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, json={})), base_url="http://127.0.0.1")
    return tui.Interface(cliente, "m", "ses_x", [])


def test_tui_soma_tokens_por_etapa_sem_duplicar():
    i = _interface()
    i._registrar_uso({"type": "step-finish", "id": "p1", "tokens": {"input": 100, "output": 20, "total": 120}})
    i._registrar_uso({"type": "step-finish", "id": "p1", "tokens": {"input": 100, "output": 20, "total": 120}})
    i._registrar_uso({"type": "step-finish", "id": "p2", "tokens": {"input": 50, "output": "x"}})
    assert sum(a for a, _ in i.uso_io.values()) == 100  # p2 inválido é ignorado (saída não inteira)


@pytest.mark.parametrize("comando", ["/usage", "/uso"])
def test_tui_usage_mostra_linhas_do_relatorio(comando):
    async def rodar():
        i = _interface()
        i.base = "https://gateway.teste/v1"
        i.inicio_ms = 123.0
        i._registrar_uso({"type": "step-finish", "id": "p1", "tokens": {"input": 9, "output": 3, "total": 12}})
        with patch.object(passe1, "uso_sessao", return_value=["linha A", "linha B"]) as uso:
            await i.enviar(comando)
        uso.assert_called_once_with("https://gateway.teste/v1", 123.0, 9, 3)
        return i.transcricao.text
    texto = asyncio.run(rodar())
    assert "linha A" in texto and "linha B" in texto


def test_tui_usage_erro_nao_derruba_a_interface():
    async def rodar():
        i = _interface()
        with patch.object(passe1, "uso_sessao", side_effect=OSError("x")):
            await i.enviar("/usage")
        return i.transcricao.text
    assert "Não foi possível consultar o uso (OSError)" in asyncio.run(rodar())
