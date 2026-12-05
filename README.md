# CLI do Passe1

Agente de programação no terminal com conta Passe1, saldo pré-pago,
seleção de modelos e integração com o gateway.

## Instalação

```sh
curl -fsSL https://passe.dehor.com.br/cli/install.sh | sh

# depois use direto, de qualquer pasta:
passe1 login
passe1 agent
```

Para atualizar, execute novamente o instalador acima. A versão no PyPI pode estar desatualizada; prefira o instalador do site.

O comando `passe1` em terminal interativo abre a interface própria do Passe1. Ela usa o motor OpenCode em segundo plano para executar o agente. Na interface, use `/ajuda` para ver comandos, `/imagem CAMINHO` para anexar uma imagem e Ctrl+O para inserir uma nova linha. O login e o saldo continuam disponíveis por `passe1 login` e `passe1 status`. O código do OpenCode é distribuído sob licença MIT, preservada em `passe1_engine/OPENCODE_LICENSE.txt`.

Para construir a partir do código-fonte, inicialize o submódulo (`git submodule update --init --recursive`), instale Bun 1.3.14 e execute `python scripts/build-engine.py` seguido de `python -m build --wheel`. O wheel inclui o motor nativo para a plataforma em que foi construído. Ele não depende de um OpenCode instalado separadamente.

### Verificar a assinatura da release

Cada release traz `SHA256SUMS` (hash de todos os arquivos publicados) e `SHA256SUMS.sigstore.json`, a assinatura Sigstore sem chave gerada pelo workflow de release do GitHub Actions. O instalador sempre confere o SHA-256 do wheel. Com o [cosign](https://docs.sigstore.dev/cosign/system_config/installation/) instalado, ele também confere a assinatura e recusa a instalação se ela não bater; o `install.sh` e o `install.ps1` fazem o mesmo com o `install.py`. Para exigir a assinatura (falhar se não houver cosign ou assinatura), use `PASSE1_EXIGIR_ASSINATURA=1`.

Para conferir à mão, baixe `SHA256SUMS`, `SHA256SUMS.sigstore.json` e o arquivo da release e rode:

```sh
cosign verify-blob --bundle SHA256SUMS.sigstore.json \
  --certificate-identity-regexp '^https://github\.com/Passe-1/passe1-cli/\.github/workflows/release\.yml@refs/tags/v[0-9]+\.[0-9]+\.[0-9]+$' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com SHA256SUMS
sha256sum -c --ignore-missing SHA256SUMS   # no macOS: shasum -a 256 -c --ignore-missing SHA256SUMS
```

Releases anteriores à 0.9.1 não têm assinatura; o instalador avisa e segue sem verificar.

## Uso

```sh
# abrir o navegador, autorizar a conta e selecionar uma chave existente
passe1 login

# ou entrar diretamente com uma chave de API
passe1 login --key

# saldo, chaves e modelo padrão
passe1 status
passe1 status --json
passe1 keys
passe1 keys create
passe1 usage --dias 7      # chamadas, tokens, custo e saldo em R$
passe1 config model MODELO_COM_TOOLS
passe1 models

# agente interativo
passe1 agent
# macOS e Linux: bloqueia escrita e rede dos comandos aprovados
passe1 agent --sandbox
# /limpar inicia outro contexto; /sair encerra

# voltar a uma conversa depois de fechar o terminal
passe1 --continue            # sessão mais recente desta pasta (atalho: -c)
passe1 --continue ID         # aquela sessão
passe1 --resume              # escolhe numa lista (atalho: -r)
passe1 --resume ID

# salvar e retomar explicitamente a mesma sessão
passe1 agent --session projeto "investigue o bug"
passe1 agent --session projeto "continue"

# conversar (uma pergunta, stdin ou REPL; /sair encerra, /limpar zera)
passe1 chat "explique closures em 3 linhas"
passe1 chat
passe1 chat --model mimo-v2.6-flash "oi"
echo "resuma isto" | passe1 chat

# agente de programação: execute dentro do diretório do projeto
passe1 agent "investigue o bug, corrija e execute os testes"
passe1 agent --model MODELO_COM_TOOLS "explique a estrutura do projeto"

# imagem local (o modelo precisa aceitar visão)
passe1 chat --image captura.png "descreva a tela"
passe1 agent --image captura.png "corrija a interface"

# imagem e vídeo (modelos e preços em reais vêm do gateway)
passe1 midia
passe1 imagem "um gato astronauta" --modelo MODELO
passe1 imagem "mude a cor do carro" --ref foto.png --sim
passe1 video "ondas no mar" --segundos 6
# mostra o preço antes e pergunta; --sim autoriza o gasto sem perguntar.
# Os arquivos vão para ./passe1-midia (ou --saida PASTA). Mídia só usa saldo pago.

# skills locais (SKILL.md do Codex ou de ~/.config/passe1/skills)
passe1 skills
passe1 chat --skill revisor "revise este texto"
# no REPL: /skill NOME ativa, /skill mostra a ativa, /skill off desativa
# (a ativa fica salva e vale para as proximas sessoes)
# /model mostra o atual, /model ID troca sem sair do chat

# modelos e status
passe1 models
passe1 status
passe1 models --json   # saida maquina para scripts
passe1 status --json
passe1 logout

# apontar um harness para o Passe1 (faz backup do config atual)
passe1 setup codex
```

Opções globais: `--base-url` (aponta para outro gateway, ex. o local) e
`--versao`. Prioridade do modelo: `--model`, `PASSE1_MODEL`, configuração
salva e, por fim, padrão do CLI. Login de conta exige HTTPS, exceto localhost. `--image` pode ser repetido e
aceita PNG, JPEG, GIF ou WebP, com até 4 MiB no total. As imagens são enviadas
ao modelo escolhido; o suporte a visão depende do modelo e do gateway.

Ao sair da interface, o Passe1 mostra `Para continuar: passe1 --continue ID`. A retomada volta ao histórico real da conversa e, na interface interativa, restaura o último modelo usado (a menos que você passe `--model`). `--continue` e `--resume` valem para as sessões da pasta atual e não combinam com `--session`.

Na interface, `/usage` (ou `/uso`) mostra os tokens da conversa, o custo em R$ desde que você abriu o Passe1, os últimos 7 dias e o saldo. O custo vem do extrato da conta, então inclui outros usos da mesma conta no período, e só aparece com login de conta (`passe1 login`). Sem custo registrado (uso de passe), a CLI avisa em vez de inventar um valor.

## Diagnóstico

`passe1 doctor` confere a versão (contra a última release), o motor do agente, a conexão com o gateway, se a chave é aceita, o saldo, o modelo padrão, o terminal (interativo, tamanho, UTF-8), a colagem de imagem, o isolamento de comandos e as permissões de `~/.config/passe1`. Cada linha vem como `ok`, `aviso` ou `ERRO`, com a dica de correção. Sai com código 1 se houver erro. `passe1 doctor --json` devolve o mesmo para scripts. Nunca imprime a chave.

## Testes

```sh
python -m pip install -r requirements.txt
python -m pytest tests -q   # sem rede (httpx MockTransport)
```

## Desenvolvimento e releases

Instale as dependências de `requirements.txt` e execute a suíte acima antes de enviar um pull request. O CI verifica os testes em Python 3.10 e 3.12. Uma release no GitHub gera um wheel como artefato.

O gateway que serve o instalador mantém atualmente uma cópia do CLI. Alterações neste repositório precisam ser sincronizadas com o gateway e publicadas nele para chegar pelo instalador do site. A publicação no PyPI depende da configuração do Trusted Publisher; não presuma que uma release no GitHub atualize o PyPI.

## Notas

- A sessão e a chave ficam em `~/.config/passe1`, com permissões restritas.
  Ao trocar de conta, selecione novamente a chave; a sessão é vinculada ao
  gateway usado no login. Use `passe1 logout` para encerrar a sessão e apagar
  as credenciais locais.
- O chat usa streaming (SSE); se o gateway responder JSON simples, a CLI
  entende mesmo assim.
- O REPL guarda historico em ~/.config/passe1/history (setas funcionam).
- O agente exige um modelo com suporte a chamadas de ferramentas. Ele lista
  e lê arquivos dentro do projeto, mostra o diff antes de criar ou editar
  arquivos e pede aprovação para cada alteração e comando. Comandos aprovados
  executam no shell normal, com as permissões do usuário e acesso à rede;
  revise-os antes de aceitar. O conteúdo lido é enviado ao modelo escolhido.
  Arquivos com nomes sensíveis conhecidos, como `.env` e chaves privadas, exigem
  aprovação antes da leitura e são ignorados pela busca. Essa identificação não
  encontra todos os segredos possíveis; revise seu projeto e os comandos aprovados.
- `agent --sandbox` bloqueia escrita em qualquer local e rede para comandos aprovados (macOS: Seatbelt; Linux: bubblewrap com filtro seccomp que também nega sockets Unix); testes ou builds que precisam gravar arquivos podem falhar. Não bloqueia leitura de arquivos externos nem acesso a variáveis de ambiente; não o use como proteção de segredos. Em plataformas sem suporte, essa opção é recusada. Processos que se desvinculam do grupo podem continuar após o comando. Sem a opção, comandos aprovados não têm esse isolamento.
- O agente mantém a conversa e as ferramentas estáveis entre chamadas e envia
  um ID de conversa ao gateway para favorecer afinidade de cache. Quando o
  modelo informa tokens reutilizados, o CLI mostra esse número; a taxa efetiva
  depende do modelo e do provedor e não é garantida.
- `setup codex` pede `export PASSE1_API_KEY=$(cat ~/.config/passe1/key)` no
  terminal.

Em macOS e Linux, `agent --session` salva mensagens, saídas e imagens em `~/.config/passe1/sessions/`, com acesso restrito ao usuário. No Windows, o comando usa sessões do motor OpenCode, guardadas no estado isolado de `~/.config/passe1/opencode/`; elas não são compatíveis com as sessões do agente legado. O histórico pode conter dados sensíveis. Sessões nomeadas são vinculadas ao projeto, gateway, modelo e chave usados na criação.

No Linux, `agent --sandbox` exige o [bubblewrap](https://github.com/containers/bubblewrap) (`sudo apt install bubblewrap`) e namespaces de usuário liberados; no Ubuntu 24.04 pode ser preciso `sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0`. O `passe1 doctor` diz qual peça falta. No Windows a opção continua recusada: não há primitiva nativa sem privilégio de administrador que bloqueie escrita e rede de um processo filho (AppContainer exige conceder ACLs na sua pasta de projeto e o bloqueio de rede exige regra de firewall de administrador). A verificação de links reduz, mas não elimina, corridas causadas por outro processo local que altere diretórios simultaneamente.


A CI aceita o marcador `[windows-only]` em commits de desenvolvimento para executar somente os dois runners Windows. Essa execução mantém o gate da matriz completa vermelho; o commit final deve ser enviado sem o marcador para executar os seis alvos. A release continua exigindo todos os builds.

Quando um formatador automático estiver habilitado, o Passe1 preserva o conteúdo aprovado e informa que a formatação automática foi omitida se não for possível preservar a configuração do projeto com segurança. O formatador pode ser executado manualmente no terminal após aprovação. A busca informa quando atinge o limite de 10.000 arquivos candidatos.

No macOS e Linux, ao usar imagens, o CLI mantém cópias temporárias privadas até o motor encerrar e tenta removê-las ao sair. Uma interrupção abrupta do supervisor, como `SIGKILL`, pode deixar resíduos no diretório temporário do sistema; nesse caso, remova manualmente as pastas `passe1-cli-images-*` que não pertençam a processos ainda ativos.

No Windows, a edição segura recusa arquivos acima de 64 MiB e arquivos abertos para gravação por outro programa; salve e feche o editor antes de tentar novamente. A recuperação de uma edição interrompida usa `passe1 recover CAMINHO` e exige confirmação em terminal.

As credenciais locais no Windows usam permissões restritas à conta atual. Se um arquivo antigo tiver permissões compartilhadas, o CLI preserva o arquivo e informa seu caminho; remova-o e faça login novamente para criar uma credencial protegida. Se uma atualização for interrompida, execute `passe1 recover-credential CAMINHO` em um terminal e confirme a recuperação indicada pelo CLI.

Movimentações com `apply_patch` usam journal e guardam cópias em quarentena. Se uma operação for interrompida, use `passe1 recover-move CAMINHO_DO_JOURNAL` em um terminal para revisar o diff sanitizado e confirmar a recuperação. As cópias e o journal permanecem após a operação; a revisão integral recusa conteúdo acima de 1 MiB. No Windows, se a interrupção ocorrer antes do registro da identidade do arquivo temporário, o CLI preserva esse arquivo e informa seu caminho para inspeção e limpeza manual. O journal não garante proteção contra processos maliciosos do mesmo usuário, e um pseudoterminal não comprova presença humana.

O build do motor adquire automaticamente a trava cooperativa do submódulo. Para aplicar ou reverter patches manualmente, execute toda a sequência sob `python scripts/vendor_lock.py -- <comando>`; não execute operações Git diretas em `vendor/opencode` em paralelo com o build.

### Colagem e anexos na interface

Cole texto multilinha no prompt e pressione Enter para enviar. Ctrl+J, Ctrl+O ou uma barra invertida seguida de Enter inserem nova linha. Setas para cima e para baixo recuperam entradas anteriores; Tab completa comandos e caminhos em `/anexar` e `/imagem`.

Cole ou arraste o caminho de um arquivo para prepará-lo, ou use `/anexar CAMINHO`. `/anexos` lista a seleção e `/remover N` remove um item. Ctrl+V ou Alt+V tenta anexar uma imagem da área de transferência quando houver uma ferramenta nativa disponível; a colagem de texto segue o atalho do terminal. Arquivos potencialmente sensíveis exigem confirmação explícita antes da leitura.

São aceitos textos UTF-8 até 256 KiB e imagens PNG, JPEG, GIF ou WebP, com limite total de 4 MiB por envio. Arquivos remotos e links são recusados. Clipboard de imagem depende do suporte do sistema e das ferramentas disponíveis; a interface informa quando não há imagem ou ferramenta compatível.
