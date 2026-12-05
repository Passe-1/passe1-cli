import hashlib
import importlib.util
import io
from pathlib import Path
from urllib.error import HTTPError

import pytest
from pip._vendor.packaging.tags import Tag

spec = importlib.util.spec_from_file_location('instalador', Path(__file__).parents[1] / 'scripts' / 'install.py')
modulo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(modulo)

NOME = 'passe1-0.9.1-py3-none-any.whl'
TAG = 'v0.9.1'
URL = f'https://github.com/Passe-1/passe1-cli/releases/download/{TAG}/{NOME}'
CONTEUDO = b'wheel-de-teste'
HASH = hashlib.sha256(CONTEUDO).hexdigest()


def _publicar(monkeypatch, sums=None, bundle=b'{}', ausentes=()):
    arquivos = {NOME: CONTEUDO, 'SHA256SUMS': (sums if sums is not None else f'{HASH}  {NOME}\n').encode(), 'SHA256SUMS.sigstore.json': bundle}

    def baixar(url, destino, limite=0):
        nome = url.rsplit('/', 1)[1]
        if nome in ausentes:
            raise modulo.SemAssinatura('ausente')
        Path(destino).write_bytes(arquivos[nome])
    monkeypatch.setattr(modulo, 'baixar', baixar)


def _cosign(tmp_path, codigo):
    script = tmp_path / 'cosign'
    script.write_text(f'#!/bin/sh\necho "$@" > {tmp_path}/args\nexit {codigo}\n')
    script.chmod(0o755)
    return str(script)


def test_hash_esperado_le_formato_sha256sum(tmp_path):
    sums = tmp_path / 'SHA256SUMS'
    sums.write_text(f'{"a" * 64}  outro.whl\n{HASH} *{NOME}\n')
    assert modulo.hash_esperado(sums, NOME) == HASH
    with pytest.raises(RuntimeError, match='não consta'):
        modulo.hash_esperado(sums, 'faltando.whl')


def test_sem_cosign_confere_sha_e_avisa(tmp_path, monkeypatch, capsys):
    _publicar(monkeypatch)
    wheel = modulo.baixar_e_verificar(TAG, URL, tmp_path, cosign=None)
    assert wheel.read_bytes() == CONTEUDO
    assert 'instale o cosign' in capsys.readouterr().out


def test_sha_diferente_aborta_antes_de_instalar(tmp_path, monkeypatch):
    _publicar(monkeypatch, sums=f'{"0" * 64}  {NOME}\n')
    with pytest.raises(RuntimeError, match='SHA-256'):
        modulo.baixar_e_verificar(TAG, URL, tmp_path, cosign=None)


def test_cosign_valida_com_identidade_do_workflow(tmp_path, monkeypatch, capsys):
    _publicar(monkeypatch)
    cosign = _cosign(tmp_path, 0)
    modulo.baixar_e_verificar(TAG, URL, tmp_path, cosign=cosign)
    args = (tmp_path / 'args').read_text()
    assert 'verify-blob' in args and 'release\\.yml@refs/tags/' in args and 'token.actions.githubusercontent.com' in args
    assert 'Assinatura Sigstore verificada' in capsys.readouterr().out


def test_cosign_recusa_assinatura_invalida(tmp_path, monkeypatch):
    _publicar(monkeypatch)
    with pytest.raises(RuntimeError, match='inválida'):
        modulo.baixar_e_verificar(TAG, URL, tmp_path, cosign=_cosign(tmp_path, 1))


def test_identidade_aceita_so_tag_de_release_do_repo():
    import re
    ok = 'https://github.com/Passe-1/passe1-cli/.github/workflows/release.yml@refs/tags/v0.9.1'
    assert re.fullmatch(modulo.IDENTIDADE, ok)
    for ruim in (ok.replace('Passe-1', 'Outro'), ok.replace('refs/tags/v0.9.1', 'refs/heads/main'), ok.replace('release.yml', 'x.yml'), ok + 'x'):
        assert not re.fullmatch(modulo.IDENTIDADE, ruim)


def test_release_antiga_sem_assinatura_instala_com_aviso(tmp_path, monkeypatch, capsys):
    _publicar(monkeypatch, ausentes=('SHA256SUMS', 'SHA256SUMS.sigstore.json'))
    assert modulo.baixar_e_verificar(TAG, URL, tmp_path, cosign=None).name == NOME
    assert 'sem assinatura' in capsys.readouterr().out


def test_exigir_assinatura_recusa_release_sem_assinatura_e_sem_cosign(tmp_path, monkeypatch):
    monkeypatch.setenv('PASSE1_EXIGIR_ASSINATURA', '1')
    _publicar(monkeypatch, ausentes=('SHA256SUMS',))
    with pytest.raises(RuntimeError, match='não tem assinatura'):
        modulo.baixar_e_verificar(TAG, URL, tmp_path, cosign=None)
    _publicar(monkeypatch)
    with pytest.raises(RuntimeError, match='exige o cosign'):
        modulo.baixar_e_verificar(TAG, URL, tmp_path, cosign=None)


def test_wheel_ausente_da_erro_claro(tmp_path, monkeypatch):
    _publicar(monkeypatch, ausentes=(NOME,))
    with pytest.raises(RuntimeError, match='não está mais disponível'):
        modulo.baixar_e_verificar(TAG, URL, tmp_path)


def test_baixar_recusa_origem_estranha_e_respeita_limite(tmp_path, monkeypatch):
    with pytest.raises(RuntimeError, match='Origem'):
        modulo.baixar('https://malicioso.example/x.whl', tmp_path / 'x')
    with pytest.raises(RuntimeError, match='Origem'):
        modulo.baixar('http://github.com/Passe-1/passe1-cli/releases/download/v1/x', tmp_path / 'x')
    monkeypatch.setattr(modulo, 'urlopen', lambda *a, **k: io.BytesIO(b'x' * 2048))
    with pytest.raises(RuntimeError, match='maior'):
        modulo.baixar(URL, tmp_path / 'x', limite=1024)
    monkeypatch.setattr(modulo, 'urlopen', lambda *a, **k: io.BytesIO(b'ok'))
    modulo.baixar(URL, tmp_path / 'y')
    assert (tmp_path / 'y').read_bytes() == b'ok'


def test_baixar_404_vira_sem_assinatura_e_outros_erros_passam(tmp_path, monkeypatch):
    def erro(codigo):
        def abrir(*a, **k):
            raise HTTPError(URL, codigo, 'x', {}, None)
        return abrir
    monkeypatch.setattr(modulo, 'urlopen', erro(404))
    with pytest.raises(modulo.SemAssinatura):
        modulo.baixar(URL, tmp_path / 'x')
    monkeypatch.setattr(modulo, 'urlopen', erro(500))
    with pytest.raises(HTTPError):
        modulo.baixar(URL, tmp_path / 'x')


def test_main_instala_o_arquivo_verificado_e_nao_a_url(tmp_path, monkeypatch):
    chamadas = []
    monkeypatch.delenv('PASSE1_SPEC', raising=False)
    monkeypatch.setattr(modulo, 'urlopen', lambda *a, **k: io.StringIO('[]'))
    monkeypatch.setattr(modulo.json, 'load', lambda r: [{'tag_name': TAG, 'assets': [{'name': NOME, 'browser_download_url': URL}]}])
    monkeypatch.setattr(modulo.shutil, 'which', lambda n: '/bin/pipx' if n == 'pipx' else None)
    _publicar(monkeypatch)
    monkeypatch.setattr(modulo.subprocess, 'run', lambda cmd, check: chamadas.append(cmd))
    import pip._vendor.packaging.tags as tags
    monkeypatch.setattr(tags, 'sys_tags', lambda: [Tag('py3', 'none', 'any')])
    assert modulo.main() == 0
    assert chamadas[0][:3] == ['/bin/pipx', 'install', '--force'] and chamadas[0][3].endswith(NOME) and not chamadas[0][3].startswith('http')


def test_main_aborta_se_a_verificacao_falha(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv('PASSE1_SPEC', raising=False)
    monkeypatch.setattr(modulo, 'urlopen', lambda *a, **k: io.StringIO('[]'))
    monkeypatch.setattr(modulo.json, 'load', lambda r: [{'tag_name': TAG, 'assets': [{'name': NOME, 'browser_download_url': URL}]}])
    monkeypatch.setattr(modulo.shutil, 'which', lambda n: None)
    _publicar(monkeypatch, sums=f'{"0" * 64}  {NOME}\n')
    monkeypatch.setattr(modulo.subprocess, 'run', lambda *a, **k: pytest.fail('não pode instalar'))
    import pip._vendor.packaging.tags as tags
    monkeypatch.setattr(tags, 'sys_tags', lambda: [Tag('py3', 'none', 'any')])
    assert modulo.main() == 1
    assert 'SHA-256' in capsys.readouterr().err
