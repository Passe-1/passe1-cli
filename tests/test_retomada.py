import argparse
import asyncio
import json
import subprocess
from unittest.mock import patch

import httpx
import pytest

import passe1
from passe1_engine import launcher, retomada, tui

A = 'ses_aaa111'
B = 'ses_bbb222'
C = 'ses_ccc333'


def _sessoes(pasta):
    return [
        {'id': A, 'title': 'antiga', 'updated': 1000, 'directory': str(pasta)},
        {'id': B, 'title': 'New session - 2026-12-05', 'updated': 3000, 'directory': str(pasta)},
        {'id': C, 'title': 'outra pasta', 'updated': 9000, 'directory': '/outra'},
        {'id': 'ses_sub', 'title': 'x (@explore subagent)', 'updated': 8000, 'directory': str(pasta)},
        {'id': 'invalido', 'title': 'x', 'updated': 8000, 'directory': str(pasta)},
        'lixo',
    ]


def test_filtrar_so_da_pasta_do_mais_novo_ao_mais_antigo(tmp_path):
    ids = [s['id'] for s in retomada.filtrar(_sessoes(tmp_path), tmp_path)]
    assert ids == [B, A]


def test_filtrar_recusa_formato_invalido(tmp_path):
    with pytest.raises(TypeError):
        retomada.filtrar({}, tmp_path)


def test_sessoes_da_pasta_le_json_do_motor(tmp_path):
    saida = json.dumps(_sessoes(tmp_path))
    with patch.object(retomada.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, saida, '')) as run:
        assert [s['id'] for s in retomada.sessoes_da_pasta('opencode', {}, tmp_path)] == [B, A]
    assert run.call_args.args[0][1:3] == ['session', 'list']
    with patch.object(retomada.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, ' ', '')):
        assert retomada.sessoes_da_pasta('opencode', {}, tmp_path) == []


def test_resolver_id_ultima_e_erros(tmp_path):
    s = retomada.filtrar(_sessoes(tmp_path), tmp_path)
    assert retomada.resolver(A, s, interativo=False) == (A, None)
    assert retomada.resolver('ses_zzz', s, interativo=False)[1] == 'Sessão não encontrada nesta pasta.'
    assert retomada.resolver('ultima', s, interativo=False) == (B, None)
    assert retomada.resolver('ultima', [], interativo=True)[1] == 'Nenhuma sessão salva nesta pasta.'
    assert 'id da sessão' in retomada.resolver('lista', s, interativo=False)[1]


def test_lista_escolhe_por_numero_e_cancela(tmp_path):
    s = retomada.filtrar(_sessoes(tmp_path), tmp_path)
    linhas = []
    assert retomada.resolver('lista', s, interativo=True, entrada=lambda _: '2', saida=linhas.append) == (A, None)
    texto = '\n'.join(linhas)
    assert 'sem título' in texto and 'antiga' in texto and B in texto
    assert retomada.resolver('lista', s, interativo=True, entrada=lambda _: '', saida=linhas.append)[0] is None
    invalido = []
    assert retomada.resolver('lista', s, interativo=True, entrada=lambda _: '9', saida=invalido.append)[0] is None
    assert 'Escolha inválida' in invalido[-1]

    def eof(_):
        raise EOFError
    assert retomada.resolver('lista', s, interativo=True, entrada=eof)[0] is None


def test_data_invalida_nao_quebra_lista():
    assert retomada._quando('x') == '--/-- --:--'


def _args(**kw):
    base = dict(continuar=None, retomar=None, session=None, tarefa=[])
    base.update(kw)
    return argparse.Namespace(**base)


def test_pedido_retomada_normaliza_flags():
    assert passe1._pedido_retomada(_args()) is None
    assert passe1._pedido_retomada(_args(continuar='ultima')) == 'ultima'
    assert passe1._pedido_retomada(_args(retomar='lista')) == 'lista'
    assert passe1._pedido_retomada(_args(continuar=A)) == A
    a = _args(continuar='corrija o bug', tarefa=['agora'])
    assert passe1._pedido_retomada(a) == 'ultima'
    assert a.tarefa == ['corrija o bug', 'agora']
    assert a.retomada == 'ultima'


def test_pedido_retomada_recusa_combinacoes():
    with pytest.raises(ValueError):
        passe1._pedido_retomada(_args(continuar='ultima', retomar='lista'))
    with pytest.raises(ValueError):
        passe1._pedido_retomada(_args(continuar='ultima', session='x'))


def test_parser_aceita_atalhos_do_agente():
    args = passe1.montar_parser().parse_args(['agent', '-c'])
    assert args.continuar == 'ultima' and args.retomar is None
    args = passe1.montar_parser().parse_args(['agent', '--resume', A])
    assert args.retomar == A


@pytest.mark.parametrize('flags', [['-c'], ['--continue'], ['-r', A], ['--resume']])
def test_main_com_flag_na_raiz_vai_para_o_agente(flags, monkeypatch):
    monkeypatch.setattr(passe1.sys.stdin, 'isatty', lambda: True)
    monkeypatch.setattr(passe1.sys.stdout, 'isatty', lambda: True)
    with patch.object(launcher, 'iniciar', return_value=0) as iniciar:
        assert passe1.main(flags) == 0
    assert iniciar.call_args.kwargs['tui'] is True
    assert iniciar.call_args.kwargs['agente'].retomada


def test_main_mostra_erro_de_combinacao_invalida(capsys):
    assert passe1.main(['-c', '-r']) == 1
    assert 'só um' in capsys.readouterr().out


def _ambiente(tmp_path, monkeypatch, sessoes, **kw):
    monkeypatch.chdir(tmp_path)
    args = argparse.Namespace(base_url=None, model=kw.get('model'), session=None, sandbox=False, image=None,
                              tarefa=kw.get('tarefa', []), retomada=kw.get('retomada'), continuar=None, retomar=None)
    saida = json.dumps(sessoes)
    return args, [
        patch.object(launcher.Path, 'is_file', return_value=True),
        patch.object(launcher.passe1, '_ler_chave', return_value='sk-passe1-ficticia'),
        patch.object(launcher.passe1, '_dir_config', return_value=tmp_path),
        patch.object(launcher, '_catalogo', return_value={'glm-5.3-flash': {'name': 'm'}}),
        patch.object(launcher.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, saida, '')),
    ]


def test_launcher_retoma_ultima_no_modo_run(tmp_path, monkeypatch):
    args, patches = _ambiente(tmp_path, monkeypatch, _sessoes(tmp_path.resolve()), retomada='ultima', tarefa=['siga'])
    capturado = {}
    with patches[0], patches[1], patches[2], patches[3], patches[4], \
         patch.object(launcher, '_executar_motor', side_effect=lambda a, env: capturado.update(a=a) or 0):
        launcher.iniciar([], agente=args)
    assert capturado['a'][capturado['a'].index('--session') + 1] == B
    assert 'siga' in capturado['a']


def test_launcher_retoma_no_tui_pede_restaurar_modelo(tmp_path, monkeypatch):
    args, patches = _ambiente(tmp_path, monkeypatch, _sessoes(tmp_path.resolve()), retomada=A)
    with patches[0], patches[1], patches[2], patches[3], patches[4], \
         patch('passe1_engine.tui.iniciar', return_value=0) as ini:
        launcher.iniciar([], agente=args, tui=True)
    assert ini.call_args.kwargs['sessao'] == A
    assert ini.call_args.kwargs['restaurar_modelo'] is True


def test_launcher_com_modelo_explicito_nao_restaura(tmp_path, monkeypatch):
    args, patches = _ambiente(tmp_path, monkeypatch, _sessoes(tmp_path.resolve()), retomada=A, model='glm-5.3-flash')
    with patches[0], patches[1], patches[2], patches[3], patches[4], \
         patch('passe1_engine.tui.iniciar', return_value=0) as ini:
        launcher.iniciar([], agente=args, tui=True)
    assert ini.call_args.kwargs['restaurar_modelo'] is False


def test_launcher_falha_com_mensagem_sem_sessao(tmp_path, monkeypatch, capsys):
    args, patches = _ambiente(tmp_path, monkeypatch, [], retomada='ultima')
    with patches[0], patches[1], patches[2], patches[3], patches[4]:
        assert launcher.iniciar([], agente=args) == 1
    assert 'Nenhuma sessão salva' in capsys.readouterr().out


def test_launcher_falha_se_motor_nao_lista(tmp_path, monkeypatch, capsys):
    args, patches = _ambiente(tmp_path, monkeypatch, [], retomada='ultima')
    with patches[0], patches[1], patches[2], patches[3], \
         patch.object(launcher.subprocess, 'run', side_effect=subprocess.TimeoutExpired('x', 1)):
        assert launcher.iniciar([], agente=args) == 1
    assert 'listar as sessões' in capsys.readouterr().out


def _rodar_tui(mensagens, restaurar):
    def responder(req):
        if req.url.path.endswith('/message'):
            return httpx.Response(200, json=mensagens)
        return httpx.Response(200, json={})

    criado = httpx.AsyncClient
    fabrica = lambda **kw: criado(transport=httpx.MockTransport(responder), **kw)

    async def sem_eventos(self):
        self.conectado.set()

    async def sem_app(self):
        return None

    with patch.object(tui.httpx, 'AsyncClient', fabrica), \
         patch.object(tui.Interface, 'eventos', sem_eventos), \
         patch.object(tui.Application, 'run_async', sem_app):
        return asyncio.run(tui._executar('http://127.0.0.1:1', 'x', 'padrao', 'ses_x1', [], '', ('padrao', 'antigo'), restaurar))


def _msgs():
    return [
        {'info': {'role': 'user', 'model': {'providerID': 'passe1', 'modelID': 'antigo'}}, 'parts': [{'type': 'text', 'text': 'oi'}]},
        {'info': {'role': 'assistant'}, 'parts': [{'type': 'text', 'text': 'olá'}]},
    ]


def test_tui_restaura_modelo_e_mostra_como_continuar(capsys):
    seen = {}
    original = tui.Interface.__init__

    def init(self, *a, **k):
        original(self, *a, **k)
        seen['i'] = self
    with patch.object(tui.Interface, '__init__', init):
        assert _rodar_tui(_msgs(), True) == 0
    assert seen['i'].modelo == 'antigo'
    assert 'Para continuar: passe1 --continue ses_x1' in capsys.readouterr().out


def test_tui_sem_restaurar_mantem_modelo(capsys):
    seen = {}
    original = tui.Interface.__init__

    def init(self, *a, **k):
        original(self, *a, **k)
        seen['i'] = self
    with patch.object(tui.Interface, '__init__', init):
        _rodar_tui(_msgs(), False)
    assert seen['i'].modelo == 'padrao'


def test_tui_sessao_vazia_nao_mostra_dica(capsys):
    _rodar_tui([], True)
    assert 'Para continuar' not in capsys.readouterr().out
