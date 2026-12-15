# Etapa 04 · MCP: a sua I.A. lendo os seus dados

**Módulo:** M2 · **Precisa de VPS:** não

## O que você ganha

O Claude, o Codex ou o Cursor conversando com o seu app: "quais foram meus 5 melhores posts do mês e o que eles têm em comum?". É o MCP do módulo 1, agora dentro do seu próprio produto.

## O pedido ao agente

```text
Etapa 04 da trilha (trilha/etapas/04-mcp.md). Adiciona um servidor MCP em /mcp na API,
por HTTP, protegido por um token (MCP_TOKEN no .env, comparado em tempo constante).
Ferramentas só de leitura: get_status, get_insights_summary(days) e list_recent_posts(limit, order_by).
Um comando no terminal imprime o token para eu colar no meu cliente.
Me mostra o plano antes de escrever código.
```

## O que construir

- Servidor MCP montado em `/mcp` (SDK oficial de MCP para Python, transporte HTTP).
- Autenticação por `Authorization: Bearer`, comparação em tempo constante, sem token = 404 ou 401.
- Três ferramentas de leitura, com descrições claras (é o que a I.A. lê para decidir qual usar).
- Leituras compartilhadas com o painel (a mesma função serve a página e a ferramenta).
- Comando `mcp-token` que imprime o token só num terminal.

## Fica de fora

Ferramentas que escrevem (criar campanha, agendar post) entram no M3, junto com as funções delas. **A I.A. nunca manda mensagem**: essa regra vale para sempre.

## Critérios de aceite

- [ ] `claude mcp add --transport http ... http://localhost:PORTA/mcp --header "Authorization: Bearer ..."` (ou o equivalente do seu cliente) conecta.
- [ ] A pergunta dos 5 melhores posts responde com os seus dados reais.
- [ ] Sem token ou com token errado, `/mcp` recusa.

## Testes

- Autenticação: sem token, token errado, token certo.
- Cada ferramenta devolve o formato esperado com dados de exemplo.

## Referência no produto

`backend/app/mcp_server.py` (autenticação e `build_server`), `backend/app/queries.py`, `docs/mcp.md` (como conectar cada cliente e o modelo de ameaça). Testes: `backend/tests/test_mcp.py`.

## Armadilhas

- O comando que conecta o cliente tem o token: no terminal, comece a linha com um espaço para ela não ir para o histórico.
- Descrição de ferramenta vaga faz a I.A. escolher errado. Escreva para quem nunca viu o app.
