<p align="center">
  <img src="docs/assets/banner.svg" alt="insta-watcher: comentou a palavra, recebeu no direct" width="100%">
</p>

# insta-watcher

Automação de Instagram self-hosted e de código aberto. Alguém comenta uma palavra-chave no seu post ou reel e recebe o seu link por DM, pela API oficial da Meta. Junto vêm um Chat no direct com fluxos de botões e respostas com I.A., insights do perfil e análise de concorrentes. Tudo num painel seu, sem mensalidade por contato.

Uma instalação atende uma conta profissional do Instagram (Criador ou Comercial). Cada pessoa instala a sua, com o próprio app na Meta.

## O que faz

- **Comentário → DM**: palavras-chave por post ou em qualquer post, sem diferenciar maiúsculas e acentos, com resposta pública opcional. Nunca envia duas vezes para o mesmo comentário e respeita o limite de 750 DMs por hora da Meta.
- **Respostas a stories e mensagens no direct** com palavra-chave.
- **Seguir para liberar**: o link só vai para quem segue a conta.
- **Chat**: caixa de entrada, fluxos com botões de resposta rápida, mensagens de acompanhamento dentro da janela de 24h, etiquetas, e o modo humano (a automação sai de cena quando você responde).
- **Respostas com I.A.** (opcional): responde o que nenhum fluxo pegou, com a sua base de conhecimento, e passa para você quando não sabe.
- **Insights**: alcance, formatos, horários, público e o que fazer em seguida.
- **Agenda**: calendário de posts (foto, carrossel e reel) com legenda, data e hora; arraste para mudar o dia. Reel com vídeo de até 300 MB, prévia tocando e escolha da capa. Precisa de endereço público, porque a Meta baixa as imagens e os vídeos do seu servidor.
- **Concorrência** (opcional): coleta perfis públicos, classifica os posts em massa e escreve um relatório com ideias de conteúdo.
- **MCP para assistentes de I.A.**: Claude, Cursor e outros clientes MCP leem insights, campanhas, entregas, conversas e agenda, criam e pausam campanhas e agendam posts por conversa. Nunca enviam mensagem.

## Comece pelo seu computador

O caminho mais curto: tudo no seu computador, sem servidor, sem domínio e sem publicar o app na Meta. Você já vê **insights** do perfil, **concorrência** e conversa com os seus dados por um assistente de I.A. (**MCP**). Comentário que vira DM e o Chat ficam para quando a instalação tiver endereço público. Passo a passo e o que funciona em cada modo: `docs/local.md`.

```sh
./scripts/setup.sh --mode local
```

## No ar, numa VPS

Para o comentário virar DM, o Chat responder e a Agenda publicar sozinha, a instalação precisa de endereço público. Numa VPS com Ubuntu e 2 GB, um agente de código instala por SSH a partir do seu computador: você cria uma chave só para a VPS, dá um apelido (`ssh minha-vps`) e pede. Os segredos você digita no seu terminal. A instalação já blinda a VPS (usuário sem root, SSH só por chave, fail2ban, atualizações automáticas), e o gateway limita requisições por IP e pode fechar o painel para os seus IPs. Passo a passo: `docs/vps.md`; o que protege o quê: `docs/security.md`.

## Instalar

Precisa de Docker. Funciona num servidor com domínio, atrás de um proxy que você já tenha, ou no seu próprio computador com um túnel.

```sh
git clone https://github.com/Liga-da-I-A/insta-watcher.git
cd insta-watcher
./scripts/setup.sh
```

O script pergunta o que precisa, gera os segredos, sobe tudo e mostra o que colar no app da Meta. Depois:

1. **App da Meta**: `docs/meta-setup.md`, passo a passo, com tokens, webhook e publicação.
2. **Conferir**: `./scripts/iw doctor` diz o que falta.

Detalhes de cada modo de publicação, atualização e backup: `docs/deploy.md`.

### Com um agente de código

O repositório foi feito para um agente instalar com você. No Claude Code, abra a pasta e rode `/setup`. No Codex, no Cursor ou em outro agente, peça: *"siga a seção 'Setup assistido por agente' do AGENTS.md"* (e *"no modo local"*, se for só no seu computador). O agente confere a máquina (e instala o Docker e o Git, se faltar), escolhe o modo com você e conduz o app da Meta. Numa VPS, ele entra por SSH (`docs/vps.md`). Os segredos você digita no seu terminal, nunca no chat.

## Construa o seu do zero

A pasta `trilha/` é uma trilha de construção: o mesmo tipo de app, feito por você com um agente de código, uma etapa por vez, do esqueleto ao comentário que vira DM. Cada etapa tem o pedido ao agente, os critérios de aceite e onde olhar no código pronto. Comece por `trilha/README.md`. Faz parte da trilha "Seu próprio ManyChat" da Liga da IA.

## Requisitos da Meta

- Conta profissional no Instagram e uma conta no Facebook (para o painel de desenvolvedores).
- Não precisa de CNPJ, App Review nem verificação de empresa para usar na sua própria conta.
- Atender contas de terceiros com o mesmo app exige App Review e verificação de empresa. Este projeto não foi feito para isso.

## O que não faz

- Não é um serviço hospedado nem multi-conta.
- Não pede senha do Instagram nem automatiza navegador. A coleta de concorrentes (opcional) lê só perfis públicos, por um serviço externo (Apify).
- Não envia sequências nem broadcast: a Meta só permite responder a quem escreveu, em até 24 horas.

## Como funciona

```
                         ┌─ /webhook, páginas legais, /mcp ─> api (FastAPI) ──> SQLite
Meta, I.A. ──> gateway ──┤                                      │
Navegador ─────> (Caddy) └─ painel ─> web (Next.js) ────────────┘──> API do Instagram
```

Um processo Python com fila em SQLite, sem Redis nem Postgres. Arquitetura em `docs/architecture.md`.

## Documentação

| | |
|---|---|
| `docs/local.md` | No seu computador: o que funciona sem servidor e o passo a passo curto |
| `docs/vps.md` | Numa VPS com um agente por SSH: chave, DNS, setup, Meta e teste |
| `docs/deploy.md` | Instalar, modos de publicação, atualizar, backup |
| `docs/meta-setup.md` | App da Meta, passo a passo |
| `docs/dashboard.md` | O painel, página por página |
| `docs/architecture.md` | Como funciona por dentro, decisões e limites |
| `docs/data-model.md` | Tabelas e retenção |
| `docs/api.md` | Endpoints |
| `docs/security.md` | Ameaças, controles e cuidados com dados pessoais |
| `docs/mcp.md` | Servidor MCP: ferramentas, como conectar Claude, Cursor e outros, segurança do token |
| `AGENTS.md` | Comandos e regras para quem (ou o agente que) mexe no código |
| `trilha/` | Trilha de construção: o app do zero, com um agente, etapa por etapa |

## Aviso

Projeto independente, sem vínculo com a Meta ou o Instagram. As políticas, limites e termos da Meta valem para quem usa, e uma automação mal configurada pode levar a restrições na conta. Quem instala é responsável pelos dados pessoais que coleta (comentários, nomes de usuário, conversas). `docs/security.md` lista os cuidados, e as páginas de privacidade servidas pela instalação são um modelo para você adaptar.

## Licença

MIT. Veja `LICENSE`.
