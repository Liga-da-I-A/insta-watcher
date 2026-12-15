# AGENTS.md

Regras operacionais para qualquer agente de código neste repositório. Contexto do projeto em `CLAUDE.md`.

## Estado do repositório

Funcional de ponta a ponta. O `backend/` tem webhook, dispatcher, worker com fila e rate limit, reconciliador, token criptografado com refresh, retenção, páginas legais, insights, concorrência, Chat (fluxos e I.A. no direct), agenda de posts, API de admin, servidor MCP (`/mcp`) e a CLI de operação (com `doctor`). O `frontend/` tem o painel completo. A raiz tem o `docker-compose.yml` (API, painel e gateway Caddy), o `deploy/` tem o Caddyfile e o `scripts/` tem o setup, a CLI e o backup. Não invente comando que não esteja listado aqui. Se faltar um, proponha e adicione a este arquivo.

## Layout previsto

```
backend/
  app/
    main.py            # entrypoint ASGI (app = create_app())
    factory.py         # create_app + lifespan que inicia os loops
    config.py          # pydantic-settings, recusa segredo ausente ou fraco
    logging_setup.py   # redação de query string e Bearer nos logs
    cli.py             # CLI de operação até o painel existir
    campaigns.py       # validação e gravação de campanhas
    schedule.py        # regras e ações da agenda (painel e MCP)
    queries.py         # leituras compartilhadas: campanhas, entregas, Chat, insights (painel e MCP)
    mcp_server.py      # servidor MCP em /mcp: ferramentas, auth por MCP_TOKEN (docs/mcp.md)
    publisher.py       # loop que publica os posts da agenda
    dispatcher.py      # webhook_event -> delivery + jobs (idempotência)
    maintenance.py     # retenção, ledger e refresh de token
    status.py          # snapshot para /api/v1/status e `cli status`
    db.py              # engine, sessão, PRAGMAs do SQLite
    models.py          # SQLAlchemy
    meta/              # cliente httpx, erros, limites, assinatura do webhook
    matching.py        # normalização e match de palavra-chave
    queue.py           # claim, retry, lease dos jobs
    ratelimit.py       # janela deslizante de 750/h
    worker.py          # processa jobs (comentário, DM, postback)
    reconciler.py      # polling de segurança
    insights.py        # sincronizador de insights (só leitura na Meta, cache em insight_*)
    competitors.py     # concorrência: coleta no Apify, classificação com o JEV, relatório
    competitor_taxonomy.py  # perguntas do JEV (configuração por nicho, TAXONOMY_VERSION)
    apify.py           # cliente do Apify (run, status, dataset)
    integrations.py    # chaves do Apify e do OpenRouter: .env ou conectadas pelo painel (login, colar)
    openrouter.py      # cliente do OpenRouter (Decisions API do JEV e chat do relatório)
    chat.py            # DMs: contatos, roteamento (fluxo, campanha, I.A.), eco e modo humano
    chat_worker.py     # envia o chat_outbox (mesmas regras de UNCONFIRMED da fila)
    chat_ai.py         # prompt e resposta da I.A. no direct
    flows.py           # validação de fluxos e a config do Chat (tabela setting)
    tokens.py          # criptografia e refresh
    login_throttle.py  # contador de falhas de login do painel
    api_models.py      # corpos da API de admin (origem dos tipos do frontend)
    errors.py          # envelope de erro de /api/
    export_openapi.py  # gera o OpenAPI sem servidor nem segredos reais
    routers/           # public.py (webhook, redirect, health), admin.py, insights.py, competitors.py, chat.py
  alembic/
  tests/
  Dockerfile
frontend/
  app/                 # Next.js App Router
  components/          # ui.tsx (botão, cartão, campo, diálogo, selos), icons.tsx (SVG próprios), charts.tsx (gráficos SVG sem dependência), nav, brand, theme-toggle, post-picker, post-thumb, phone-preview
  lib/                 # env, sessão (jose), login, BFF, clientes do OpenAPI, regras puras com teste (attention, campaign-form, chat, competitors, dm-preview, insights, insights-advice)
  tests/               # vitest: sessão, origem, BFF, login, proxy, regras puras
  proxy.ts             # Next 16 chama de proxy o que antes era middleware: CSP com nonce e sessão
  Dockerfile           # painel em container (Next standalone)
deploy/                # Caddyfile do gateway (limite por IP, PANEL_ALLOWED_IPS), gateway/Dockerfile (Caddy + caddy-ratelimit) e o compose extra para proxy em Docker
trilha/                # trilha de construção: o app do zero, uma etapa por arquivo (seção "Trilha de construção")
scripts/               # setup.sh (instalação), iw (CLI no container), backup.sh
docker-compose.yml     # api, web, gateway e túneis opcionais (docs/deploy.md)
docs/
```

## Comandos

Instalação e operação (Docker, qualquer máquina; `docs/deploy.md`):

- `./scripts/setup.sh` instala: pergunta o modo (domain, proxy, tunnel, cloudflare, local, vercel), escreve o `.env`, gera os segredos, sobe os containers e imprime o que colar na Meta. Rodar de novo é seguro (não troca segredos já gerados).
- `./scripts/setup.sh --mode MODE --yes` sem perguntas, lendo as respostas do ambiente (lista no topo do script).
- `./scripts/setup.sh --show` imprime de novo as URLs e os valores para a Meta, e a URL do MCP.
- `./scripts/setup.sh --rotate-mcp-token` troca o `MCP_TOKEN` e reinicia a API.
- `./scripts/iw mcp-token` imprime o `MCP_TOKEN` para a pessoa colar no cliente de I.A. Só imprime num terminal; um agente não deve pedir nem ler esse valor.
- `./scripts/iw doctor` confere a instalação e diz o próximo passo de cada pendência. Sai com código 1 enquanto falta algo obrigatório.
- `./scripts/iw set-token`, `./scripts/iw subscribe`, `./scripts/iw --help` a CLI de operação dentro do container.
- `docker compose up -d --build && docker compose restart gateway` sobe ou atualiza (o restart faz o Caddy reler o `deploy/Caddyfile`). `docker compose logs -f api` acompanha. As migrações rodam no boot.
- `./scripts/backup.sh` copia o banco para `backups/` com a API no ar, cifrado com uma senha (`*.db.enc`). `--decrypt ARQUIVO` abre; `BACKUP_PASSPHRASE_FILE` para rodar sem terminal (cron).

Repositório (uma vez por clone):

- `git config core.hooksPath .githooks` ativa o pre-commit com gitleaks.
- O CI (`.github/workflows/ci.yml`) roda lint, tipos e testes do backend e do frontend, gitleaks no histórico, `pip-audit` e `pnpm audit`, e valida o Caddyfile na imagem do gateway. Mudança no gateway: `docker compose build gateway` e o mesmo `caddy validate` do CI.

Backend (`cd backend`):

- `uv sync` instala dependências.
- `uv run uvicorn app.main:app --reload --workers 1` roda local.
- `uv run pytest` roda os testes.
- `uv run ruff check . && uv run ruff format --check .` lint e formatação.
- `uv run mypy app` tipos.
- `uv run alembic upgrade head` aplica migrações.
- `uv run pytest tests/test_mcp.py` testa o servidor MCP (auth, ferramentas, escopo sem envio).
- `uv run alembic revision --autogenerate -m "mensagem"` cria migração.
- `uv run python -m app.export_openapi ../frontend/openapi.json` grava o schema da API para o frontend. Rode depois de mudar rota ou modelo da API.
- `uv run python -m app.cli --help` comandos administrativos (`set-token`, `subscribe`, `status`, `mcp-token`, `pause`, `resume`, `posts`, `campaign create|list|pause|resume|delete`, `deliveries`, `events`). Token sempre por prompt, nunca por argumento. Com Docker: `./scripts/iw ...`.

Windows com Smart App Control: a extensão compilada do SQLAlchemy 2.1 é bloqueada ("An Application Control policy has blocked this file"). Contorno local, só no `.venv`: `DISABLE_SQLALCHEMY_CEXT=1 uv pip install --reinstall --no-binary sqlalchemy sqlalchemy==<versão do uv.lock>` e depois `uv run --no-sync ...`. Um `uv sync` desfaz o contorno. Na imagem Linux isso não acontece.

Frontend (`cd frontend`):

- `pnpm install`, `pnpm dev`, `pnpm lint`, `pnpm typecheck`, `pnpm test`.
- `pnpm hash-password` gera o `ADMIN_PASSWORD_HASH` (argon2id), pedindo a senha sem eco.
- Fixados de propósito: `typescript` em 5.9 (o `openapi-typescript` não roda no TypeScript 7 nativo) e `eslint` em 9 (o `eslint-plugin-react` do `eslint-config-next` quebra no ESLint 10). Antes de subir qualquer um dos dois, rode `pnpm gen:api` e `pnpm lint`.

Windows com Smart App Control: o binário nativo do SWC é bloqueado, e o Turbopack exige o nativo. Localmente use `pnpm exec next dev --webpack` e `pnpm exec next build --webpack`. Na Vercel e na imagem Docker (Linux) o padrão funciona, então o script `build` não muda.
- `pnpm gen:api` regenera os tipos a partir de `frontend/openapi.json` (gerado pelo `app.export_openapi`).

## Convenções

- Python 3.12, type hints em tudo, pydantic v2, async de ponta a ponta. Nada de chamada bloqueante dentro do event loop.
- Datas em UTC, guardadas como timestamps ISO ou inteiros. Nunca datetime ingênuo.
- SQL só pelo SQLAlchemy ou com parâmetros ligados. Nunca montar SQL com f-string.
- Toda mudança de schema vem com migração Alembic.
- Os limites da Meta (750 por hora, 20 caracteres de título de botão, 3 botões, janela de 24h, delays de backoff) ficam em `backend/app/meta/limits.py`, em um lugar só.
- Código, identificadores e mensagens de commit em inglês. Documentação em português do Brasil. Textos da interface passam por um único arquivo de mensagens, para traduzir depois.
- Commits no formato Conventional Commits.

## Regras que não se negociam

1. Valide a assinatura do webhook sobre o corpo bruto, antes de qualquer parse. Compare com `hmac.compare_digest`.
2. Compare verify token e tokens de admin em tempo constante.
3. O handler do webhook só grava e responde 200. O processamento acontece no worker.
4. Idempotência: nunca remova o `UNIQUE(campaign_id, source_id)` nem a checagem antes de enviar.
5. Erro ambíguo de envio vira `UNCONFIRMED`. Não reenvie automaticamente.
6. Nunca registre em log: token do Instagram, segredos de app, `API_ADMIN_TOKEN`, senha, URL com query string de chamada à Meta, texto de comentário em nível INFO.
7. Não use fallback de segredo no código. Se a variável não existe, a aplicação não sobe.
8. Todo URL de destino de link rastreado passa por validação (somente `https`, host não vazio, sem credenciais embutidas).
9. Exportação CSV neutraliza células que começam com `=`, `+`, `-` ou `@`.
10. Um processo só. Não adicione Redis, Celery ou Postgres sem discussão.

## Testes obrigatórios

Cada item abaixo precisa de teste automatizado antes de a fase fechar:

- Assinatura do webhook: válida, inválida, ausente, corpo alterado.
- Matcher: acento (`preço` e `preco`), maiúsculas, palavra inteira contra parcial, emoji, várias palavras.
- Idempotência: o mesmo comentário entregue duas vezes (webhook duplicado, webhook mais polling) gera uma DM.
- Filtro de comentário próprio e de eco de DM.
- Rate limit: 750 envios na janela bloqueiam o 751º e agendam para quando abrir vaga, e o contador sobrevive a reinício.
- Classificação de erro: rejeição confirmada contra ambígua, e o que cada uma dispara.
- Reconciliador: ignora comentário já respondido pelo dono e respeita o teto por varredura.
- Recuperação de crash: job que estava `RUNNING` no reinício vira `UNCONFIRMED` se já houve chamada à Meta, e volta a `PENDING` se não houve.

## Definição de pronto

- Testes passam, lint e tipos limpos.
- Migração incluída se o schema mudou.
- `docs/` atualizado se comportamento, endpoint ou variável de ambiente mudou. Variável nova entra no `.env.example`.
- Nenhum segredo, token ou payload real de webhook no diff.

## Pergunte antes de

- Adicionar dependência nova.
- Mudar qualquer constante em `meta/limits.py`.
- Tocar em autenticação, criptografia ou validação de assinatura.
- Apagar ou renomear coluna.
- Qualquer coisa que torne o projeto multi-conta ou multi-usuário.

## Segurança

Checklist completo em `docs/security.md`. Vulnerabilidade encontrada vai para o canal privado descrito em `SECURITY.md`, nunca para issue pública.

## Setup assistido por agente

Para um agente (Claude Code, Codex, Cursor e afins) instalar o insta-watcher para alguém. No Claude Code, `/setup` carrega este roteiro.

1. Leia `docs/deploy.md` e `docs/meta-setup.md` antes de agir. Numa VPS, leia também `docs/vps.md` e siga "Instalando numa VPS por SSH", abaixo.
2. **Pré-requisitos.** Se `docker` ou `git` não existir na máquina, ofereça instalar antes de tudo (`docs/local.md`, "Antes de tudo"): no Windows, `winget install -e --id Git.Git` e `winget install -e --id Docker.DockerDesktop` (o Docker Desktop pede o WSL 2 e uma reinicialização); no macOS, `brew install git` e `brew install --cask docker`; no Ubuntu, `curl -fsSL https://get.docker.com | sh`. Mostre o comando e espere a pessoa aprovar. Depois de instalar o Docker Desktop, a pessoa precisa abri-lo uma vez.
3. Descubra sozinho o que dá: `docker info`, `docker compose version`, se é um servidor (IP público, portas 80 e 443 livres: `ss -ltnp` ou `docker ps`), se já existe um proxy reverso, se há um domínio apontando para a máquina (`dig +short DOMINIO`). Pergunte só o que não dá para descobrir: onde vai rodar, o domínio e o email de contato público.
4. Escolha o modo com a pessoa. Se ela quer só métricas, concorrência e o MCP, ou só conhecer o painel, recomende `local` (`docs/local.md`): não precisa de servidor, domínio, webhook nem publicar o app. Comentário vira DM, Chat e publicação da Agenda pedem endereço público. Modos: `domain` (servidor com domínio e portas 80/443 livres), `proxy` (já existe um proxy; use `deploy/compose.proxy-network.yml` se ele roda em Docker), `tunnel` (computador da pessoa, para testar), `cloudflare` (túnel fixo), `local` (só olhar o painel), `vercel`.
5. **Segredos nunca passam pelo chat.** Os dois segredos do app da Meta, o token do Instagram, as chaves do OpenRouter e do Apify e a senha do painel são digitados pela própria pessoa, no terminal dela (Apify e OpenRouter também pelo botão "Conectar com..." em Configurações, `docs/integrations.md`, que dispensa copiar chave): `./scripts/setup.sh --mode MODE` (prompts ocultos) e `./scripts/iw set-token`. Os segredos gerados (`ENCRYPTION_KEY`, `MCP_TOKEN` e afins) o script cria sozinho. Para ligar um assistente ao MCP, a pessoa roda `./scripts/iw mcp-token` no terminal dela e cola no cliente (`docs/mcp.md`). Se a pessoa colar um segredo na conversa, avise para trocar.
6. Conduza o `docs/meta-setup.md` um passo por vez, com os valores exatos de `./scripts/setup.sh --show`. O app da Meta precisa da instalação no ar antes do passo do webhook. No modo `local`, a ordem é a de `docs/local.md`: passos 1 a 3 da Meta, `setup.sh --mode local`, passos 4 e 5 (colando o token), `iw set-token`, e para aí.
   - Antes de cada passo na Meta, diga o que a pessoa vai ver e o que deve copiar; depois de cada um, peça que ela confirme e confira o que der (`docker compose ps`, `./scripts/iw doctor`).
   - Se a pessoa estiver no Windows, os scripts rodam no Git Bash ou no WSL. Confira se o Docker Desktop está aberto (`docker info`) antes do setup.
   - Para a pessoa digitar um segredo no terminal dela, diga o comando exato e espere ela voltar. Não rode você mesmo um comando que pede segredo.
7. Termine com `./scripts/iw doctor` sem nenhuma linha `XX`, e proponha o teste de ponta a ponta: comentar uma palavra-chave de outra conta e ver a DM chegar (Diagnóstico mostra o webhook recebido). No modo `local`, o teste é outro: no painel, **Insights › Atualizar agora**, e conferir que os posts e os números aparecem. Se a pessoa usa um assistente de I.A., ofereça ligar o MCP (`docs/local.md`, seção do assistente).
8. Não mude `ENCRYPTION_KEY` de uma instalação existente, não apague o volume `insta_watcher_data` e não publique portas da API: tudo passa pelo gateway.

### Instalando numa VPS por SSH

O agente roda no computador da pessoa e entra na VPS por um apelido SSH. O passo a passo para a pessoa, com todos os comandos, está em `docs/vps.md`: siga a ordem de lá.

1. **Acesso.** Peça o apelido (`ssh minha-vps`) e teste com `ssh minha-vps 'uname -a'`. Se ainda não existir, conduza os passos 1 a 3 do `docs/vps.md` (chave `ed25519` só para esta VPS, chave pública na VPS, apelido em `~/.ssh/config`). **Nunca leia, imprima, copie ou peça a chave privada** (`~/.ssh/vps_insta` e afins); a pública (`.pub`) pode.
2. **Cada comando remoto é `ssh minha-vps '...'`**, não interativo, mostrado à pessoa antes de rodar. Nada de sessão interativa aberta pelo agente.
3. **Conferir a máquina:** `uname -a`, `free -h` (2 GB ou mais; com menos, proponha swap), `df -h /`, `ss -ltnp` (portas 80 e 443 livres? se não, o modo é `proxy`), `docker ps` se já houver Docker.
4. **DNS:** `dig +short DOMINIO` tem de devolver o IP da VPS antes do setup. Sem domínio, proponha `insta.IP-COM-HIFENS.sslip.io`.
5. **Preparar** (`docs/vps.md`, passo 5): pacotes, Docker, firewall (`ufw allow 22/tcp` **antes** de `ufw --force enable`). Lembre a pessoa de liberar as mesmas portas no firewall do painel do provedor, se houver.
6. **Blindar, obrigatório** (`docs/vps.md`, passo 6), nesta ordem e sem pular:
   1. criar o usuário `deploy` com a mesma chave, no grupo `docker`, e `/opt/insta-watcher` dele;
   2. **parar e pedir à pessoa** que teste `ssh -i ~/.ssh/vps_insta deploy@IP` numa segunda janela e troque `User root` por `User deploy` no `~/.ssh/config`. Não siga sem a confirmação dela;
   3. desligar root e senha em `/etc/ssh/sshd_config.d/00-insta-watcher.conf`, sempre com `sshd -t` antes do `reload`;
   4. fail2ban no `sshd` e `unattended-upgrades`;
   5. conferir: `sshd -T` com `permitrootlogin no` e `passwordauthentication no`, `fail2ban-client status sshd`, `ufw status`.

   Se a VPS já tiver um usuário sem root com chave, use-o no lugar do `deploy`. Se algo falhar no meio, pare e explique o acesso de emergência (console web do provedor).
7. **Instalar como `deploy`:** `git clone https://github.com/Liga-da-I-A/insta-watcher.git /opt/insta-watcher`. O setup é da pessoa, no terminal dela, com `-t`: `ssh -t minha-vps "cd /opt/insta-watcher && ./scripts/setup.sh --mode domain"`. Diga o comando e espere ela voltar. O mesmo vale para `./scripts/iw set-token`, `./scripts/iw mcp-token` e `./scripts/backup.sh` (pede a senha do backup).
8. **Conferir:** `curl -s https://DOMINIO/health`, `ssh minha-vps 'cd /opt/insta-watcher && ./scripts/setup.sh --show'` para as URLs da Meta, e no fim `ssh minha-vps 'cd /opt/insta-watcher && ./scripts/iw doctor'` sem linha `XX`.
9. **Meta:** conduza `docs/meta-setup.md` como no item 6 do roteiro acima, com o login pelo botão (passo 5) e os passos 6 e 8. O teste final é o comentário de outra conta virando DM.
10. **Fechar:** ofereça `PANEL_ALLOWED_IPS` se a pessoa tiver IP fixo (`docs/vps.md`, "Painel só para os seus IPs"), lembre o 2FA nas contas (e-mail, Meta, provedor, domínio, GitHub) e o primeiro backup cifrado.

## Trilha de construção

A pasta `trilha/` ensina a construir, com um agente, um app do nível do insta-watcher a partir do zero, numa pasta separada da pessoa. É material de curso; o produto continua sendo o resto do repositório. Comece por `trilha/README.md`.

Quando a pessoa pedir para fazer uma etapa ("faz a etapa 02 da trilha"):

1. Leia `trilha/README.md` e o arquivo da etapa (`trilha/etapas/NN-*.md`) inteiro antes de agir.
2. Trabalhe **na pasta do projeto da pessoa**, nunca neste repositório. Se não souber qual é, pergunte.
3. Apresente o **plano** (arquivos, decisões, testes) e espere aprovação antes de escrever código.
4. Use o código deste repositório só como **referência** (a seção "Referência no produto" de cada etapa diz onde olhar). Explique o que pegou de lá; não copie arquivos inteiros sem dizer.
5. A etapa termina quando os **critérios de aceite** passam e os testes listados rodam verdes. Mostre a saída dos testes.
6. Um commit por etapa, com a mensagem `etapa NN: <resumo>`, para a pessoa poder voltar (`git log`, `git revert`).
7. As regras de segredo valem igual: chave e token só no terminal da pessoa, `.env` no `.gitignore` desde a etapa 00.
