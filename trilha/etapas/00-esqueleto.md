# Etapa 00 · Esqueleto: API, painel com senha e Docker

**Módulo:** M2 · **Precisa de VPS:** não

## O que você ganha

Um projeto vazio, mas de pé: `docker compose up` sobe uma API e um painel, o painel pede senha, e os testes rodam. Toda etapa seguinte encaixa aqui.

## O pedido ao agente

```text
Etapa 00 da trilha (trilha/etapas/00-esqueleto.md). Nesta pasta vazia, monta o esqueleto:
API em FastAPI (Python 3.12, uv) com SQLite e Alembic, painel em Next.js com TypeScript,
login por uma senha de admin, e um docker-compose.yml que sobe os dois.
Configuração só por variável de ambiente, com .env.example e .env no .gitignore.
Me mostra o plano antes de escrever código.
```

## O que construir

- `backend/`: FastAPI com `GET /health` devolvendo `{"status": "ok"}`; configuração com `pydantic-settings` que **recusa subir** se faltar segredo obrigatório; SQLite com Alembic e uma primeira migração (pode ser uma tabela `setting`); `pytest` configurado.
- `frontend/`: Next.js (App Router) com uma página de login (uma senha só, guardada como hash argon2 no `.env`) e uma página inicial protegida por sessão em cookie `httpOnly`.
- O painel fala com a API **pelo servidor do Next** (o navegador nunca vê o token da API).
- `docker-compose.yml` com `api` e `web`; só o `web` publica porta, em `127.0.0.1`.
- `.env.example` com todas as variáveis, `.gitignore` com `.env`, `README.md` com como subir.

## Fica de fora

Instagram, gateway Caddy e HTTPS (etapa 05).

## Critérios de aceite

- [ ] `docker compose up -d --build` sobe os dois containers sem erro.
- [ ] `http://localhost:3000` (ou a porta escolhida) pede senha; senha errada recusa, certa entra.
- [ ] Sem o segredo no `.env`, a API se recusa a subir com uma mensagem clara.
- [ ] `uv run pytest` no backend e `pnpm test` no frontend passam.
- [ ] `git status` não mostra `.env`.

## Testes

- `/health` responde 200.
- A configuração falha sem o segredo obrigatório.
- O login aceita a senha certa e recusa a errada.

## Referência no produto

- `backend/app/config.py` (segredo obrigatório e fraco recusado), `backend/app/factory.py`, `backend/app/db.py` (PRAGMAs do SQLite), `backend/alembic/`.
- `frontend/lib/session.ts`, `frontend/lib/login.ts`, `frontend/app/login/`, `frontend/proxy.ts`, `frontend/lib/bff.ts` (o painel falando com a API pelo servidor).
- `docker-compose.yml`, `backend/Dockerfile`, `frontend/Dockerfile`.

## Armadilhas

- No Windows sem Docker, o Smart App Control pode bloquear binários nativos (`AGENTS.md` da raiz, "Comandos"). Dentro do Docker isso não acontece.
- Hash argon2 tem `$`: no `.env`, entre aspas simples.
