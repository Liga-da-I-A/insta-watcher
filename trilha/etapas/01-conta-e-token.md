# Etapa 01 · A conta do Instagram: token guardado com segurança

**Módulo:** M2 · **Precisa de VPS:** não

## O que você ganha

O seu app conhece a sua conta: você cola o token uma vez, ele confere na Meta, mostra o seu @ e guarda o token cifrado. O token se renova sozinho.

## O pedido ao agente

```text
Etapa 01 da trilha (trilha/etapas/01-conta-e-token.md). Quero colar o token do Instagram
(começa com IG) por um comando no terminal, sem eco, e pela página de Configurações do painel.
O app valida na API do Instagram, guarda o token cifrado no banco e mostra o @ da conta.
Renovação automática antes de vencer. O token nunca aparece em log.
Me mostra o plano antes de escrever código.
```

## O que construir

- Cliente HTTP assíncrono (`httpx`) para `graph.instagram.com`, com os erros da Meta virando exceções com nome.
- Tabela `account` (uma linha: conta única), com o token **cifrado** (chave `ENCRYPTION_KEY` no `.env`) e a data de validade.
- Comando de terminal `set-token` que pede o token sem eco, chama `/me` e guarda. Nunca aceita o token como argumento.
- Página **Configurações** no painel: estado da conta (@, validade) e campo para colar um token novo.
- Tarefa periódica que renova o token quando faltarem 20 dias.
- Redação nos logs: token, query string de chamada à Meta e cabeçalho `Authorization` nunca aparecem.

## Fica de fora

O botão "Conectar com o Instagram" (OAuth). Ele pede URL de retorno com HTTPS; entra na etapa 05.

## Critérios de aceite

- [ ] `set-token` com o token certo mostra o seu @; com lixo, mostra o erro da Meta sem quebrar.
- [ ] No banco, o token não está legível.
- [ ] A página Configurações mostra a conta e a validade.
- [ ] Os logs, depois de um `set-token`, não têm o token.

## Testes

- Cifrar e decifrar o token; chave errada falha com erro claro.
- A renovação só acontece quando está perto de vencer.
- O filtro de log remove token e query string.

## Referência no produto

`backend/app/tokens.py`, `backend/app/meta/client.py`, `backend/app/meta/errors.py`, `backend/app/logging_setup.py`, `backend/app/cli.py` (`set-token`), `backend/app/maintenance.py` (renovação), `frontend/app/(dashboard)/settings/`. Testes: `backend/tests/test_tokens.py`, `test_logging.py`.

## Armadilhas

- Token que começa com `EAA` é do Facebook e não serve.
- "Insufficient Developer Role": a conta não aceitou o convite de testadora no app do Instagram.
- Trocar a `ENCRYPTION_KEY` depois torna o token guardado ilegível. Gere uma vez e guarde.
