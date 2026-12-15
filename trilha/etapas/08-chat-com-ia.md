# Etapa 08 · Chat no direct, com I.A.

**Módulo:** M3 · **Precisa de VPS:** sim

## O que você ganha

Atendimento no direct: caixa de entrada, fluxos com botões, respostas com I.A. para o que nenhum fluxo pegou e o modo humano, em que a automação sai de cena quando você responde. Com isso você chega ao **produto base**.

## O pedido ao agente

```text
Etapa 08 da trilha (trilha/etapas/08-chat-com-ia.md). Chat no direct: as mensagens que
chegam pelo webhook viram contatos e conversas; fluxos com botões de resposta rápida;
quando nenhum fluxo ou campanha pega, uma resposta com I.A. pelo OpenRouter com a base de
conhecimento do meu negócio, com limite por pessoa e por hora e passando para mim quando
não sabe; e o modo humano. Tudo dentro da janela de 24h da Meta.
Me mostra o plano antes de escrever código.
```

## O que construir

- Contatos, conversas e mensagens; eco das mensagens enviadas filtrado.
- Roteamento de cada mensagem: fluxo → campanha → I.A. → você.
- Fila de saída do chat, com as mesmas regras de ambiguidade da etapa 06.
- I.A. desligada sem `OPENROUTER_API_KEY`; com limite por pessoa e por hora; prompt com a base de conhecimento.
- Modo humano: quando você responde pelo app do Instagram, a automação pausa naquela conversa.
- Páginas Chat (conversas), Fluxos e I.A.

## Critérios de aceite

- [ ] Da segunda conta, uma mensagem aparece em Conversas.
- [ ] Um fluxo com dois botões leva para a resposta certa.
- [ ] Uma pergunta fora dos fluxos recebe resposta da I.A.; uma que ela não sabe vai para você.
- [ ] Você responde pelo app e a automação para naquela conversa.

## Testes

Roteamento, janela de 24h, modo humano, limites da I.A., eco filtrado.

## Referência no produto

`backend/app/chat.py`, `chat_worker.py`, `chat_ai.py`, `flows.py`, `openrouter.py`, `routers/chat.py`, `docs/architecture.md` ("Chat"), `frontend/app/(dashboard)/chat/`. Teste: `backend/tests/test_chat.py`.

## Armadilhas

- Mensagem só para quem escreveu nas últimas 24 h. Sem broadcast, sem sequência.
- Conversa é dado pessoal: nunca em print, log em nível INFO ou fixture de teste.
- App de mensagem precisa de saída para um humano (regra da Meta): o modo humano cumpre.
