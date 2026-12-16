# No seu computador (modo local)

O jeito mais curto de usar o insta-watcher: tudo roda no seu computador, em `http://localhost:8080`, sem servidor, sem domínio e sem publicar o app na Meta. Serve para acompanhar as métricas do seu perfil, analisar concorrentes e conversar com os seus dados por um assistente de I.A. (MCP).

O que depende de a Meta **chamar** a sua instalação (comentário que vira DM, mensagens no direct) fica para quando ela tiver um endereço público: um túnel no mesmo computador ou um servidor (`docs/deploy.md`).

## O que funciona

| Recurso | No modo local | Por quê |
|---|---|---|
| Painel | sim | roda no seu computador |
| **Insights** (alcance, visualizações, formatos, melhores horários, público, melhores posts) | **sim** | o insta-watcher lê da API da Meta de tempos em tempos; a Meta não precisa chegar até você |
| **Concorrência** (perfis públicos, classificação e relatório) | **sim**, opcional | precisa das chaves do Apify e do OpenRouter, que são pagos por uso |
| **MCP** (Claude Code, Codex, Cursor, Claude Desktop lendo os seus dados) | **sim** | o assistente roda no mesmo computador e fala com `http://localhost:8080/mcp` |
| Campanhas (criar, editar, pausar) | monta, mas não entrega | ver a linha de baixo |
| Comentário → DM | **não** | a Meta avisa o comentário por webhook, que precisa de endereço público HTTPS e do app publicado (Live) |
| Chat no direct, fluxos, respostas com I.A. | **não** | mesmo motivo: as mensagens chegam por webhook |
| Agenda | planeja, mas não publica | a Meta baixa a imagem ou o vídeo do seu endereço público. Sem ele, o post fica como "Falhou" |

Quando quiser o resto, rode `./scripts/setup.sh --mode tunnel` (endereço temporário no mesmo computador) ou instale numa VPS com um agente por SSH (`docs/vps.md`). O banco e o token continuam os mesmos.

## O que você precisa

- **Docker Desktop** (Windows e macOS) ou Docker Engine (Linux), aberto. Confira com `docker info`.
- **Um terminal bash**: no Windows, o Git Bash, que vem com o [Git para Windows](https://git-scm.com/download/win), ou o WSL. O PowerShell não roda os scripts.
- **Conta profissional no Instagram** (Criador ou Comercial). Conta pessoal não tem API.
- **Uma conta no Facebook**, só para entrar no painel de desenvolvedores da Meta.

Não precisa de CNPJ, App Review, verificação de empresa, domínio nem servidor.

### Antes de tudo: instalar o Docker e o Git

Uma vez por computador. Um agente de código pode rodar estes comandos por você, com a sua aprovação.

| Sistema | Comandos |
|---|---|
| Windows 10 ou 11 | no PowerShell: `winget install -e --id Git.Git` e `winget install -e --id Docker.DockerDesktop`. O Docker Desktop pede o WSL 2 e uma reinicialização. Depois, abra o Docker Desktop uma vez e use o **Git Bash** para os comandos deste guia |
| macOS | `brew install git` e `brew install --cask docker`, ou o instalador do [Docker Desktop](https://www.docker.com/products/docker-desktop/). Abra o Docker uma vez |
| Linux (Ubuntu) | `curl -fsSL https://get.docker.com \| sh` e `sudo usermod -aG docker $USER` (saia e entre de novo) |

Confira com `docker info` (sem erro) e `git --version`. O Docker Desktop precisa da virtualização ligada no computador; se ele reclamar disso, ela fica na BIOS ou UEFI. Uns 2 GB livres de disco para as imagens.

## Passo a passo

Com um agente de código, é mais fácil: abra a pasta no Claude Code e rode `/setup`, ou peça ao Codex (ou outro agente) *"siga a seção 'Setup assistido por agente' do AGENTS.md, no modo local"*. Ele confere a máquina e conduz cada passo. Os segredos você digita no seu terminal, nunca no chat.

À mão, a ordem é esta:

1. **Criar o app na Meta**: `docs/meta-setup.md`, passos 1, 2 e 3. No passo 3 você anota a chave secreta do app e o ID do app. App novo tem só a aba "API setup with Unified login" e não tem chave secreta nem ID do app do Instagram: isso é do app antigo (anexo do `docs/meta-setup.md`).
2. **Subir o insta-watcher**, no seu terminal:

   ```sh
   ./scripts/setup.sh --mode local
   ```

   Ele pede a chave secreta do app (sem mostrar na tela) e o ID do app. Depois, o ID da configuração do login (no modo local pode pular com Enter e preencher depois) e as duas perguntas do Instagram, que são só do app antigo: Enter pula. Em seguida, um email de contato (pode deixar em branco no modo local), as chaves opcionais do OpenRouter e do Apify (Enter pula) e uma senha para o painel. A primeira vez demora alguns minutos, montando as imagens.
3. **Configuração do login e permissões**: `docs/meta-setup.md`, passo 4.
4. **Token da sua conta**: `docs/meta-setup.md`, passo 5, pelo caminho **"Colando o token"**: a sua conta como testadora do app, o convite aceito no app do Instagram e **Gerar token**. No app novo o token começa com `EAA`; no app antigo, com `IG`. Depois:

   ```sh
   ./scripts/iw set-token
   ```

   Cole o token quando ele pedir (não aparece na tela). Também dá para colar no painel, em Configurações.
5. **Conferir**:

   ```sh
   ./scripts/iw doctor
   ```

   No modo local, as linhas de webhook e de páginas legais aparecem como informação (`--`), não como erro. O que precisa estar `ok` é o token.
6. **Ver os dados**: abra `http://localhost:8080`, entre com a senha e vá em **Insights › Atualizar agora**. A primeira leitura traz os últimos 90 dias em algumas rodadas; depois o painel atualiza sozinho a cada 3 horas, enquanto o computador estiver ligado.

Os passos 6, 7 e 8 do `docs/meta-setup.md` (webhook, inscrição e publicação do app) **não** se aplicam ao modo local. O app fica em Desenvolvimento, e tudo bem: a sua conta tem função no app, então a API responde para ela.

### E o botão "Conectar com o Instagram"?

Ele pede que a URL de retorno (`http://localhost:8080/api/instagram/callback`) esteja cadastrada no app da Meta, e a Meta pode recusar endereço `http` **(verificar)**. No modo local, cole o token (passo 4). É o caminho garantido.

## O assistente de I.A. (MCP)

O setup já gera o `MCP_TOKEN`. O jeito mais fácil: no painel, **Assistente de I.A.** mostra o endereço, o token e a configuração de cada cliente pronta para copiar. Pelo terminal (ele não imprime para agentes nem para arquivo):

```sh
./scripts/iw mcp-token
```

E ligue o seu assistente ao endereço `http://localhost:8080/mcp`. Os comandos de cada cliente estão em `docs/mcp.md`; no modo local, troque o endereço `https://insta.seudominio.com/mcp` por `http://localhost:8080/mcp`. Os mais usados:

**Claude Code** (no seu terminal, com um espaço no começo para a linha não ir para o histórico):

```sh
 claude mcp add --transport http --scope user insta-watcher http://localhost:8080/mcp \
   --header "Authorization: Bearer COLE_O_TOKEN_AQUI"
```

**Codex** (`~/.codex/config.toml`, com o token numa variável de ambiente) **(verificar na sua versão do Codex)**:

```toml
[mcp_servers.insta-watcher]
url = "http://localhost:8080/mcp"
bearer_token_env_var = "IW_MCP_TOKEN"
```

Perguntas para testar: *"quais foram meus 5 melhores posts dos últimos 30 dias, por alcance?"*, *"em que horário meu público está mais online?"*, *"que formato (reel, carrossel, foto) está dando mais salvamento?"*.

## Ligar, desligar e atualizar

```sh
docker compose stop          # desliga (os dados ficam)
docker compose up -d         # liga de novo
git pull && docker compose up -d --build && docker compose restart gateway   # atualiza
```

O token do app novo (`EAA...`, login unificado) vale o que a configuração do login define: com "Nunca" (passo 4 do `docs/meta-setup.md`), não vence, e o painel mostra "Validade desconhecida". O token do app antigo (`IG...`) vale 60 dias e o insta-watcher renova sozinho quando faltam 20, **desde que esteja ligado**. Se ele vencer ou a Meta invalidar (troca de senha, sessão encerrada), o painel avisa: gere outro no app da Meta e rode `./scripts/iw set-token` de novo.

## Problemas comuns

| Sintoma | O que fazer |
|---|---|
| `Docker is installed but not running` | Abra o Docker Desktop e espere o ícone ficar verde |
| `./scripts/setup.sh: No such file` ou erro de sintaxe no Windows | Rode no Git Bash ou no WSL, não no PowerShell nem no CMD |
| O setup para em "Faltam os segredos do app da Meta" | Faça os passos 1 a 3 do `docs/meta-setup.md` e rode o setup de novo |
| Porta 8080 ocupada | `IW_PROXY_PORT=8090 ./scripts/setup.sh --mode local` e use `http://localhost:8090` |
| Insights vazios depois de "Atualizar agora" | Token sem a permissão de insights: `instagram_manage_insights` no app novo, `instagram_business_manage_insights` no antigo (passo 4 do `docs/meta-setup.md`). Gere outro e rode `./scripts/iw set-token` |
| "the token has no Instagram account assigned" no `set-token` | App novo: a conta não é ativo da configuração, falta `business_management` ou a conta não está no portfólio (`docs/meta-setup.md`, passos 2.6 e 4) |
| "Insufficient Developer Role" ao gerar o token | A conta não aceitou o convite de testadora no app do Instagram (`docs/meta-setup.md`, passo 5) |
| Conta com poucos seguidores sem dados de público | A Meta só mostra idade, gênero e cidade a partir de um mínimo de seguidores **(verificar o número atual)** |
