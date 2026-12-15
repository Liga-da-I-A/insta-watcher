# Etapa 06 · Comentário vira DM

**Módulo:** M3 · **Precisa de VPS:** sim

## O que você ganha

O ManyChat clássico: alguém comenta a palavra-chave no seu post e recebe o seu link por DM, com resposta pública opcional. Sem nunca mandar duas vezes e sem estourar o limite da Meta.

## O pedido ao agente

```text
Etapa 06 da trilha (trilha/etapas/06-comentario-vira-dm.md). Campanhas por palavra-chave:
um worker lê os eventos gravados pelo webhook, acha a campanha (palavra sem diferenciar
maiúsculas e acentos, por post ou em qualquer post), cria uma entrega única por comentário
e manda a private reply com o link, numa fila no SQLite com limite de 750 por hora.
Erro ambíguo da Meta vira UNCONFIRMED e não é reenviado. Painel com Campanhas e Entregas.
Me mostra o plano antes de escrever código, com os testes obrigatórios do AGENTS.md.
```

## O que construir

- Tabelas `campaign`, `delivery` (com `UNIQUE(campaign_id, source_id)`), `job` e `send_event`.
- Matcher: normaliza acento e maiúsculas, palavra inteira ou parcial, várias palavras.
- Dispatcher: evento → entrega + job; ignora comentário da própria conta.
- Worker: fila com lease, retry com espera crescente só para rejeição explícita, `UNCONFIRMED` para erro ambíguo, recuperação depois de reinício.
- Rate limit em janela deslizante de 60 minutos, que sobrevive a reinício.
- Resposta pública opcional, independente da DM.
- Reconciliador: busca de tempos em tempos comentários que o webhook não entregou.
- Painel: lista e construtor de campanha, lista de entregas com status.

## Fica de fora

Story reply, gatilho por DM e "seguir para liberar": boas extensões, no mesmo desenho.

## Critérios de aceite

- [ ] Da segunda conta, comentar a palavra gera **uma** DM, e ela aparece em Entregas.
- [ ] O mesmo comentário entregue duas vezes (webhook repetido, ou webhook mais reconciliador) gera uma DM só.
- [ ] Reiniciar o container no meio de um envio não duplica nem perde.

## Testes (obrigatórios, ver `AGENTS.md` da raiz, "Testes obrigatórios")

Matcher (acento, maiúsculas, palavra inteira, emoji, várias palavras), idempotência, filtro de comentário próprio, rate limit (o 751º espera), classificação de erro, reconciliador, recuperação de crash.

## Referência no produto

`backend/app/matching.py`, `dispatcher.py`, `queue.py`, `worker.py`, `ratelimit.py`, `reconciler.py`, `campaigns.py`, `meta/limits.py`, `docs/architecture.md` ("Fluxo: comentário para DM", "Fila", "Rate limit", "Classificação de erros"), `frontend/app/(dashboard)/campaigns/` e `logs/`. Testes: `test_matching.py`, `test_dispatcher.py`, `test_worker.py`, `test_reconciler.py`.

## Armadilhas

- Reenviar sozinho depois de um timeout é como se manda DM duplicada. Ambíguo não reenvia.
- Uma DM por comentário, até 7 dias depois dele: regra da Meta.
- A DM para quem não segue pode cair em Solicitações de mensagem.
