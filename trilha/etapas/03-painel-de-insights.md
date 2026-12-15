# Etapa 03 · A página de Insights no painel

**Módulo:** M2 · **Precisa de VPS:** não

## O que você ganha

Uma página que responde, num olhar, o que está funcionando no seu perfil: alcance no período, formatos que mais rendem, melhores horários, público e melhores posts.

## O pedido ao agente

```text
Etapa 03 da trilha (trilha/etapas/03-painel-de-insights.md). Com os dados da etapa 02,
cria a página Insights no painel: seletor de período (7, 30, 90 dias), cartões com alcance,
visualizações e seguidores, comparação por formato (foto, carrossel, reel), mapa de
melhores horários, público e os 10 melhores posts. Sem biblioteca de gráfico nova:
gráficos simples em SVG. A regra de cada número fica numa função com teste.
Me mostra o plano antes de escrever código.
```

## O que construir

- Endpoint de leitura na API (`/api/v1/insights?days=30`) com os agregados prontos.
- Página `/insights` no painel, com estados de "sem dados ainda" e "falta permissão".
- As contas (médias por formato, melhor horário) em funções puras, testadas, no frontend ou no backend.

## Fica de fora

Recomendação escrita por I.A. e relatório semanal: são boas extensões depois do M3.

## Critérios de aceite

- [ ] A página mostra os seus números reais e muda com o período.
- [ ] Sem dados, a página explica o que fazer ("Atualizar agora").
- [ ] Os números batem com os do app do Instagram para um post conferido à mão.

## Testes

- Agregação por formato e por horário com dados de exemplo.
- Período sem posts não quebra a página.

## Referência no produto

`frontend/app/(dashboard)/insights/`, `frontend/lib/insights.ts`, `frontend/lib/insights-format.ts`, `frontend/lib/insights-advice.ts`, `frontend/components/charts.tsx`, `backend/app/queries.py`. Teste: `frontend/tests/insights.test.ts`.

## Armadilhas

- Depois de mudar a API, gere os tipos do frontend de novo (no produto: `export_openapi` e `pnpm gen:api`), senão o painel e a API divergem em silêncio.
- Print da página com @ de quem comenta é dado pessoal: cuidado ao postar.
