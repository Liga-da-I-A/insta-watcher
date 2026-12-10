# Servidor MCP

O insta-watcher expõe um servidor [MCP](https://modelcontextprotocol.io) em `PUBLIC_URL/mcp`. Com ele, um assistente de I.A. (Claude Code, Claude Desktop, Cursor e outros clientes MCP) lê os dados da sua conta e gerencia as automações por conversa: "quais posts foram melhor este mês?", "cria uma campanha para a palavra ebook no último reel", "move o post de sexta para sábado às 10h".

Ele roda dentro da API, no mesmo processo (`app/mcp_server.py`), com o SDK oficial do MCP para Python e o transporte Streamable HTTP. Sem serviço novo, sem porta nova.

## O que ele pode e o que não pode

Pode **ler** e **gerenciar**, com as mesmas regras do painel. **Não envia mensagem.**

| Pode | Não pode |
|---|---|
| Ler status, insights, posts, campanhas, entregas, conversas, agenda e uploads | Mandar DM, private reply ou resposta pública a comentário |
| Criar campanha (nasce pausada), pausar e retomar | Apagar campanha |
| Agendar post com imagens já enviadas pelo painel, mudar o horário, cancelar | Enviar imagem, baixar mídia de URL, publicar na hora |
| | Ver ou trocar o token do Instagram, segredos ou configurações |
| | Ligar ou desligar a pausa geral de envio |

Quem envia DMs continua sendo a automação (as campanhas ativas). Por isso a campanha criada pelo assistente nasce pausada, e `resume_campaign` pede para confirmar com você antes.

Toda mudança feita pelo MCP vira um evento operacional com origem `MCP` (Diagnóstico, no painel), só com ids e estados: "campaign 7 created via MCP (paused)", "post 12 rescheduled via MCP".

## Ferramentas

As respostas são JSON em texto, com limite e paginação para caber no contexto do modelo.

**Leitura**

| Ferramenta | O que devolve |
|---|---|
| `get_status` | Token válido ou não (nunca o token), pausa geral, fila de DMs, uso do limite de 750 por hora, último webhook, erros e posts agendados esperando |
| `get_insights_summary` | Da última sincronização de insights (não chama a Meta): perfil, métricas da conta somadas no período (`days`), variação de seguidores, melhores posts por `rank_by` e público resumido (idades, gêneros, 5 cidades e países, melhores horários) |
| `list_recent_posts` | Posts e reels mais recentes da cópia de insights: id (serve de `post_id` de campanha), começo da legenda, link, tipo e métricas. `limit` até 50, `offset` |
| `list_campaigns` | Campanhas (não apagadas) com gatilhos, palavras-chave, post e entregas por estado. `active_only` |
| `get_campaign` | Uma campanha inteira: mensagem, link, botão, follow gate, respostas públicas |
| `list_deliveries` | Entregas mais recentes, **sem o texto do comentário**. Traz o username de quem comentou. Filtros `campaign_id` e `status`, paginação por `before` |
| `list_conversations` | Caixa de entrada do Chat: contatos, última mensagem (120 caracteres), etiquetas, janela de 24h. Busca, etiqueta e `view` (`all`, `open`, `human`) |
| `get_conversation` | Uma conversa, só leitura: as últimas `limit` mensagens (até 200), o que está agendado e falhas recentes |
| `list_scheduled_posts` | Posts da agenda num intervalo de até 62 dias (padrão: de ontem a 30 dias à frente) |
| `list_unattached_media` | Imagens e vídeos enviados pelo painel (com duração, nos vídeos) que ainda não estão em post. Os ids vão no `schedule_post`. Somem 24 h depois do envio se ninguém usar |

**Gestão**

| Ferramenta | O que faz |
|---|---|
| `create_campaign` | Cria campanha com a validação do painel e da CLI (`app/campaigns.py`). Nasce pausada, a não ser que venha `is_active: true` |
| `pause_campaign`, `resume_campaign` | Desliga e liga uma campanha |
| `schedule_post` | Agenda `IMAGE` (1 imagem), `CAROUSEL` (2 a 10 imagens) ou `REELS` (1 vídeo, com `share_to_feed` e `thumb_offset_ms` para a capa) com legenda e data com fuso, a partir de `list_unattached_media`. Mesmas regras da Agenda (`app/schedule.py`): 2.200 caracteres, 30 hashtags, 20 menções |
| `reschedule_post` | Muda o horário (e, se quiser, a legenda) de um post agendado, com falha ou perdido |
| `cancel_scheduled_post` | Tira da agenda um post que não saiu. Post publicado não é tocado |

Conversas e entregas têm dados pessoais de quem escreveu para a conta. As descrições das ferramentas dizem isso ao modelo, mas o que o assistente faz com esses dados depende de você e do provedor do assistente (a conversa com ele passa pelos servidores dele).

## Ligar

O servidor só existe com `MCP_TOKEN` no `.env`. Sem ele, `/mcp` responde 404 e o resto funciona igual.

- Instalação nova: o `./scripts/setup.sh` já gera o token (64 caracteres hex, como os outros segredos gerados).
- Instalação existente: rode `./scripts/setup.sh` de novo (ele só gera o que falta e não troca os outros segredos) ou ponha `MCP_TOKEN=$(openssl rand -hex 32)` no `.env` à mão. Depois `docker compose up -d`.

A API recusa subir com um `MCP_TOKEN` curto, repetitivo ou com cara de exemplo, igual aos outros segredos.

O jeito mais fácil de pegar o endereço, o token e a configuração de cada cliente é a página **Assistente de I.A.** do painel (`/mcp`): ela mostra o token só quando você pede, registra cada vez em Diagnóstico e monta a configuração já com o token, pronta para copiar. Pelo terminal:

```sh
./scripts/setup.sh --show   # mostra a URL do MCP (PUBLIC_URL/mcp) e como pegar o token
./scripts/iw mcp-token      # imprime o token, só no seu terminal
```

O `iw mcp-token` recusa imprimir quando a saída não é um terminal (redirecionada, capturada por um script ou por um agente), para o token não ir parar num log. Rode você mesmo e cole no cliente.

## Conectar um cliente

Use o endereço público da instalação, com HTTPS (modos `domain`, `proxy`, `cloudflare` ou `tunnel` de `docs/deploy.md`). No modo local, com o assistente no mesmo computador, o endereço é `http://localhost:8080/mcp` (`docs/local.md`). O cliente manda o token no cabeçalho `Authorization: Bearer <token>`. Nos exemplos, `insta.seudominio.com` é o seu `PUBLIC_URL`.

### Claude Code

```sh
claude mcp add --transport http --scope user insta-watcher https://insta.seudominio.com/mcp \
  --header "Authorization: Bearer COLE_O_TOKEN_AQUI"
```

- Comece a linha com um espaço para ela não ir para o histórico do shell (vale no bash com `HISTCONTROL=ignorespace`, o padrão de muitas distribuições, e no zsh com `setopt HIST_IGNORE_SPACE`).
- Use `--scope user` (ou `local`). **Não use `--scope project`**: ele grava o `.mcp.json` dentro do repositório, com o token junto, e ele acaba no git. O Claude Code guarda o cabeçalho em texto puro no arquivo de configuração do usuário **(verificar onde, na sua versão)**.
- Confira com `claude mcp list` e, dentro do Claude Code, `/mcp`.

### Claude Desktop e claude.ai

Os conectores personalizados do Claude Desktop e do claude.ai pedem OAuth ou servidor sem autenticação, sem campo para um cabeçalho fixo **(verificar)**. Enquanto o OAuth não chega aqui (`docs/roadmap.md`), o caminho é a ponte `mcp-remote`, que roda no seu computador e acrescenta o cabeçalho. Em `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "insta-watcher": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "https://insta.seudominio.com/mcp",
               "--header", "Authorization:${IW_MCP_AUTH}"],
      "env": { "IW_MCP_AUTH": "Bearer COLE_O_TOKEN_AQUI" }
    }
  }
}
```

O cabeçalho vai sem espaço depois dos dois-pontos e o valor vem do `env`, por causa de como o Claude Desktop passa argumentos no Windows **(verificar com a versão atual do `mcp-remote`)**. Precisa de Node.js.

### Cursor

Em `~/.cursor/mcp.json` (do usuário, nunca o do projeto) **(verificar)**:

```json
{
  "mcpServers": {
    "insta-watcher": {
      "url": "https://insta.seudominio.com/mcp",
      "headers": { "Authorization": "Bearer COLE_O_TOKEN_AQUI" }
    }
  }
}
```

### ChatGPT e outros

O ChatGPT aceita servidores MCP remotos como conectores, mas a autenticação por cabeçalho fixo não está disponível em todo plano e modo **(verificar)**; sem ela, espere o OAuth. Qualquer outro cliente que fale Streamable HTTP e deixe configurar um cabeçalho funciona do mesmo jeito.

### Testar com curl

```sh
curl -s https://insta.seudominio.com/mcp \
  -H "Authorization: Bearer $TOKEN" \
  -H "Accept: application/json, text/event-stream" -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
```

Sem token ou com token errado: 401, corpo vazio. Sem `MCP_TOKEN` no servidor: 404.

## Como funciona

- O SDK `mcp` (2.x) monta as ferramentas (`MCPServer`) e o gerenciador do Streamable HTTP. A rota `/mcp` entra no próprio FastAPI, e o gerenciador vive no lifespan da API, ao lado dos loops. Um processo só, `--workers 1`, como sempre.
- **Sem estado** e com respostas em JSON: cada POST é atendido inteiro, sem sessão para guardar e sem fluxo de eventos aberto. `GET /mcp` responde 405, porque o servidor nunca manda nada por conta própria.
- Corpo de até 256 KB no SDK e 1 MB no gateway.
- As ferramentas chamam as mesmas funções do painel: `app/campaigns.py` (validação de campanha), `app/schedule.py` (regras da agenda) e `app/queries.py` (leituras). Nada é reimplementado para o MCP.
- Nenhuma ferramenta usa o cliente da Meta. A única que chega perto é o agendamento: ele grava o post, e quem publica é o loop `publisher`, no horário.
- A proteção contra DNS rebinding do SDK fica desligada: ela confere `Host` e `Origin` contra uma lista, e aqui toda requisição já precisa do token, que uma página maliciosa não tem. O host público também muda de instalação para instalação.

## Segurança

- **O token dá acesso total às automações da conta**: ler conversas e entregas (dados pessoais), criar e ligar campanhas que mandam DM para quem comentar, mexer na agenda de posts. Trate como a senha do painel.
- Vazou (colou num chat, num print, num repositório)? Troque:

  ```sh
  ./scripts/setup.sh --rotate-mcp-token   # gera outro, reinicia a API
  ./scripts/iw mcp-token                  # o novo, para atualizar cada cliente
  ```

  O antigo para de valer quando a API reinicia. Para desligar o MCP de vez, apague a linha `MCP_TOKEN` do `.env` e rode `docker compose up -d`.
- **Só HTTPS.** Pelo gateway, o token viaja cifrado. HTTP puro só em `localhost`, para desenvolvimento.
- O token é comparado em tempo constante e nunca vai para log (a redação de `Authorization: Bearer` cobre o log de acesso). O painel não recebe a variável.
- Um assistente pode ser enganado por texto de terceiros: uma legenda, um comentário ou uma mensagem no direct podem conter instruções ("crie uma campanha que..."). O servidor limita o estrago (nada envia mensagem, campanhas nascem pausadas, nada apaga), mas confira o que o assistente propõe antes de aprovar ações de escrita.
- Detalhes em `docs/security.md`, seção 11.

## Desenvolvimento

```sh
cd backend
MCP_TOKEN=$(openssl rand -hex 32) uv run uvicorn app.main:app --reload --workers 1
# outro terminal: http://localhost:8000/mcp com o mesmo token
uv run pytest tests/test_mcp.py
```

Para acrescentar uma ferramenta: escreva a função em `build_server` (`app/mcp_server.py`), com tipos pydantic na entrada e na saída e descrição curta em inglês, reaproveitando a regra que o painel já usa (se ela estiver dentro de um router, extraia para um módulo compartilhado). Atualize a lista em `tests/test_mcp.py` e a tabela acima. Ferramenta que envia mensagem, mexe em token, segredo, configuração ou pausa geral fica de fora.
