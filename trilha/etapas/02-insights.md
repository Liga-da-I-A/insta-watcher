# Etapa 02 · Insights: ler a Meta e guardar o histórico

**Módulo:** M2 · **Precisa de VPS:** não

## O que você ganha

O app lê da Meta os números da sua conta e dos seus posts e guarda um histórico no banco, sozinho, de tempos em tempos. A Meta só mostra uma janela curta; o seu app guarda tudo.

## O pedido ao agente

```text
Etapa 02 da trilha (trilha/etapas/02-insights.md). Quero um sincronizador de insights:
lê da API do Instagram os posts dos últimos 90 dias com as métricas de cada um, os totais
da conta por dia, o público (idade, gênero, cidade) e os seguidores online por hora.
Guarda no SQLite e roda a cada 3 horas, com um botão "Atualizar agora" e um comando no terminal.
Respeita o limite de chamadas da Meta. Me mostra o plano antes de escrever código.
```

## O que construir

- Tabelas para posts (`insight_post`), totais diários e fotografias do público.
- Sincronização em rodadas, com orçamento de chamadas por rodada (a Meta limita chamadas por hora).
- Tarefa periódica (a cada 3 h) no ciclo de vida do FastAPI, e o gatilho manual.
- Permissão faltando (`instagram_business_manage_insights`) vira aviso claro, não erro mudo.

## Fica de fora

A página do painel (etapa 03) e qualquer análise (o que repetir, melhores horários): aqui é só dado limpo e guardado.

## Critérios de aceite

- [ ] Depois de "Atualizar agora", o banco tem os seus posts dos últimos 90 dias com alcance e visualizações.
- [ ] Rodar de novo não duplica posts.
- [ ] Sem a permissão de insights, aparece um aviso dizendo qual permissão falta.

## Testes

- Os parsers transformam respostas reais (anonimizadas, em fixture) da Meta nos registros certos.
- O sincronizador para quando o orçamento de chamadas acaba e continua na próxima rodada.
- Tipo de mídia (foto, carrossel, reel) classificado certo.

## Referência no produto

`backend/app/insights.py` (`sync_insights`, `parse_media_insights`, `parse_online_followers`), `backend/app/loops.py`, `backend/app/routers/insights.py`, `backend/alembic/versions/0006_insights.py`, `docs/architecture.md` ("Insights"). Teste: `backend/tests/test_insights.py`.

## Armadilhas

- Dados de público só aparecem a partir de um número mínimo de seguidores [verificar o número atual na documentação da Meta].
- Os seguidores online vêm por hora num fuso da Meta; converta antes de mostrar.
- Fixture de teste nunca com dado real de seguidor: anonimize.
