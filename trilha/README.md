# Trilha de construção: o seu ManyChat do zero, com um agente

Esta pasta ensina a construir, com um agente de código (Claude Code, Codex, Cursor), um app do nível do insta-watcher a partir de uma pasta vazia. Você não copia o projeto: você pede, aprova o plano, confere os testes e guarda cada etapa no git. O código pronto do resto deste repositório serve de **referência** quando você ou o agente travar.

Faz parte da trilha **Seu próprio ManyChat**, da Liga da IA. Quer só usar o app pronto? Instale pelo `README.md` da raiz (`docs/local.md` ou `docs/vps.md`).

## Como funciona cada etapa

Cada arquivo em `etapas/` tem:

- **O que você ganha** ao fim da etapa, em uma frase;
- **O pedido ao agente**, pronto para colar;
- **O que construir** e o que fica de fora;
- **Critérios de aceite**: a etapa só termina quando todos passam;
- **Testes** que precisam existir e rodar verdes;
- **Referência no produto**: onde olhar neste repositório;
- **Armadilhas** comuns.

O ciclo é sempre o mesmo:

1. **Peça** a etapa ao agente, apontando para o arquivo dela.
2. **Leia o plano** antes de aprovar. Pergunte o que não entendeu. Plano ruim, código ruim.
3. **Confira os testes e os critérios de aceite** com os seus olhos, no terminal e no painel.
4. **Commit**: `etapa NN: resumo`. Se a próxima der errado, você volta para cá.

## As etapas

| # | Etapa | Módulo | Precisa de VPS? |
|---|---|---|---|
| 00 | [Esqueleto: API, painel com senha e Docker](etapas/00-esqueleto.md) | M2 | não |
| 01 | [A conta do Instagram: token guardado com segurança](etapas/01-conta-e-token.md) | M2 | não |
| 02 | [Insights: ler a Meta e guardar o histórico](etapas/02-insights.md) | M2 | não |
| 03 | [A página de Insights no painel](etapas/03-painel-de-insights.md) | M2 | não |
| 04 | [MCP: a sua I.A. lendo os seus dados](etapas/04-mcp.md) | M2 | não |
| 05 | [No ar: VPS, HTTPS e o webhook da Meta](etapas/05-no-ar-e-webhook.md) | M3 | sim |
| 06 | [Comentário vira DM](etapas/06-comentario-vira-dm.md) | M3 | sim |
| 07 | [Agenda: publicar na hora marcada](etapas/07-agenda.md) | M3 | sim |
| 08 | [Chat no direct, com I.A.](etapas/08-chat-com-ia.md) | M3 | sim |
| 09 | [Além do produto base: outras redes](etapas/09-alem-do-produto-base.md) | M4 | depende |

A ordem segue o que funciona sem endereço público: tudo do M2 roda no seu computador. A partir da 05, a Meta precisa chamar o seu app, e aí ele vai para a VPS. Ao fim da 08 você tem o produto base: o mesmo tipo de painel que o insta-watcher.

## Antes da etapa 00

- Docker e Git instalados (`docs/local.md`, "Antes de tudo").
- Um agente de código instalado e logado.
- O app da Meta criado em desenvolvimento, com você como testador e um token gerado (`docs/meta-setup.md`, passos 1 a 5, pelo caminho "Colando o token"). Se você já instalou o insta-watcher pronto, use o mesmo app.
- Para as etapas 00 a 04 em Python e Next.js, sem Docker: [`uv`](https://docs.astral.sh/uv/) e Node 22 com [`pnpm`](https://pnpm.io/). O agente pode instalar com você.

## Onde fica o seu código

Numa pasta **sua**, fora deste repositório:

```sh
mkdir meu-manychat && cd meu-manychat && git init
```

Abra o agente nessa pasta e diga onde está a trilha. Exemplo de primeiro pedido:

```text
A trilha de construção está em ../insta-watcher/trilha (leia o README.md e o AGENTS.md de lá,
seção "Trilha de construção"). Vamos fazer a etapa 00 aqui nesta pasta.
Me mostra o plano antes de escrever código.
```

## A stack

A mesma do insta-watcher, para a referência servir: Python 3.12 com FastAPI e SQLite na API; Next.js com TypeScript no painel; Docker Compose para subir tudo. Prefere outra stack? Pode, o agente adapta. As seções "Referência no produto" passam a servir só como ideia.

## Regras que valem em toda etapa

- **Segredo nunca no chat.** Token, chave do app, senha: no `.env` (que está no `.gitignore` desde a etapa 00) ou digitado no terminal.
- **Plano antes do código.** Se o agente começar a escrever sem plano, peça para parar e mostrar o plano.
- **Teste é a prova.** "Funcionou aqui" não fecha etapa; os testes e os critérios de aceite fecham.
- **Uma etapa por vez, um commit por etapa.**
- **As regras da Meta valem para o seu app** (`docs/meta-setup.md`, "Regras da Meta que valem sempre").
