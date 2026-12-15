# Etapa 07 · Agenda: publicar na hora marcada

**Módulo:** M3 · **Precisa de VPS:** sim

## O que você ganha

Um calendário de posts: você monta a semana no painel (foto, carrossel, reel, legenda, dia e hora) e o app publica sozinho.

## O pedido ao agente

```text
Etapa 07 da trilha (trilha/etapas/07-agenda.md). Agenda de posts: upload de imagem
(e depois vídeo de reel) para o meu servidor, servida em /media com URL pública,
posts agendados com legenda e horário, e um publicador que, na hora, cria o container
na API do Instagram, espera ficar pronto e publica. Calendário no painel, arrastar muda o dia.
Ferramentas MCP para listar e agendar. Me mostra o plano antes de escrever código.
```

## O que construir

- Upload de mídia com limite de tamanho por rota no gateway e validação de tipo.
- Tabela `scheduled_post` com estados (agendado, publicando, publicado, falhou) e o motivo da falha.
- Publicador periódico: container de mídia, espera do processamento, publicação; carrossel em itens.
- Página Agenda com calendário e editor (prévia do post).
- Ferramentas MCP `list_scheduled_posts` e `schedule_post` (agendar não é enviar mensagem, então pode).

## Critérios de aceite

- [ ] Um post agendado para daqui a 5 minutos aparece publicado no Instagram.
- [ ] Uma mídia inválida falha com motivo legível no painel.
- [ ] Pedir pelo MCP "agenda este post para amanhã às 9h" funciona.

## Testes

Transições de estado do post, publicador com a Meta simulada (sucesso, mídia ainda processando, erro), validação do upload.

## Referência no produto

`backend/app/schedule.py`, `publisher.py`, `media.py`, `routers/posts.py`, `alembic/versions/0009_scheduled_posts.py` e `0010_reels.py`, `docs/architecture.md` ("Agenda", "Reels"), `frontend/app/(dashboard)/schedule/`. Teste: `backend/tests/test_scheduled_posts.py`.

## Armadilhas

- A Meta baixa a mídia do **seu** endereço público: por isso a Agenda não publica no computador.
- Vídeo grande esbarra em limite de corpo do proxy (Cloudflare, Vercel). Ver `docs/deploy.md`.
