# Etapa 09 · Além do produto base: outras redes

**Módulo:** M4 · **Precisa de VPS:** depende da rede

## O que você ganha

O método das etapas anteriores aplicado ao que o insta-watcher não tem: YouTube, TikTok e outras funções de gestão de redes, no mesmo painel. Aqui não há código de referência: você e o agente desenham.

## O pedido ao agente (primeiro, a pesquisa)

```text
Etapa 09 da trilha (trilha/etapas/09-alem-do-produto-base.md). Quero acrescentar ao meu app
<YouTube | TikTok | outra rede>. Antes de qualquer código: pesquisa na documentação oficial
o que a API libera para uma conta como a minha (ler métricas, ler e responder comentários,
publicar), que tipo de app e de aprovação ela pede e os limites. Me traz um resumo com links
e uma proposta de primeira função pequena, no formato das etapas desta trilha.
```

Depois, escreva com o agente um arquivo `etapas/` seu, no mesmo formato (o que ganha, pedido, o que construir, critérios de aceite, testes), e siga o ciclo de sempre.

## Ideias de primeira função

- **YouTube:** métricas do canal e dos vídeos no painel de Insights, e uma ferramenta MCP para elas. Leitura costuma pedir só uma chave de API; responder comentário pede login do Google (OAuth).
- **TikTok:** métricas da sua conta. A API de desenvolvedor pede app aprovado; comece pelo que o modo sandbox libera.
- **Relatório semanal:** os insights da semana viram um texto com o que repetir, o que parar e os melhores horários, no painel e no MCP.

## Critérios de aceite (de qualquer extensão)

- [ ] A função nova tem testes e aparece no painel.
- [ ] Credenciais da rede nova só no `.env`, com a mesma regra de nunca passar pelo chat.
- [ ] O que a API oficial não libera fica fora. Raspagem é zona cinzenta de termos de uso: se usar, deixe opcional e o risco escrito.

## Armadilhas

- APIs de redes mudam rápido: anote no seu arquivo de etapa a data em que conferiu cada regra.
- App em modo de teste do Google expira o acesso em poucos dias [verificar na documentação atual].
