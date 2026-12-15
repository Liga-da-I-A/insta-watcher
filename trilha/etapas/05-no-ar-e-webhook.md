# Etapa 05 · No ar: VPS, HTTPS e o webhook da Meta

**Módulo:** M3 · **Precisa de VPS:** sim

## O que você ganha

O seu app num endereço público com HTTPS, e a Meta avisando o seu app a cada comentário e mensagem. É a porta para tudo do M3.

## O pedido ao agente

```text
Etapa 05 da trilha (trilha/etapas/05-no-ar-e-webhook.md). Duas partes.
1) Gateway Caddy no docker-compose com HTTPS automático para o meu domínio: abre só o painel,
   /webhook, /health, /mcp e as páginas /privacy, /terms e /data-deletion; a API de admin fica interna.
2) Webhook da Meta: GET /webhook responde o desafio com o verify token; POST /webhook confere
   a assinatura X-Hub-Signature-256 sobre o corpo bruto, grava o evento e responde 200, sem processar.
Depois instala na minha VPS (ssh minha-vps) seguindo o docs/vps.md do insta-watcher.
Me mostra o plano antes de escrever código.
```

## O que construir

- Gateway Caddy (`Caddyfile`) como único container com porta publicada (80 e 443).
- `GET /webhook` (verificação) e `POST /webhook` (assinatura sobre o corpo bruto, `hmac.compare_digest`, grava em `webhook_event`, responde 200).
- Páginas legais simples, com o seu email de contato.
- O botão "Conectar com o Instagram" (OAuth), agora que existe URL de retorno HTTPS.
- Página **Diagnóstico** listando os últimos eventos recebidos.

## Fica de fora

Processar o evento (etapa 06). Aqui o webhook só grava.

## Critérios de aceite

- [ ] `https://SEU_DOMINIO/health` responde `ok` com certificado válido.
- [ ] A Meta verifica e salva o webhook (`docs/meta-setup.md`, passo 6).
- [ ] Com o app publicado (passo 8) e a conta inscrita, um comentário de outra conta aparece em Diagnóstico.
- [ ] `POST /webhook` com assinatura errada responde 401 e não grava.

## Testes (obrigatórios, ver `AGENTS.md` da raiz)

Assinatura válida, inválida, ausente e corpo alterado.

## Referência no produto

`deploy/Caddyfile`, `docker-compose.yml`, `backend/app/meta/signature.py`, `backend/app/routers/public.py`, `backend/app/routers/legal.py`, `frontend/app/api/instagram/`, `docs/vps.md`, `docs/meta-setup.md` (passos 5 a 8). Testes: `backend/tests/test_signature.py`, `test_webhook.py`, `test_instagram_login.py`.

## Armadilhas

- Fazer parse do JSON antes de conferir a assinatura quebra a conferência. Corpo bruto primeiro.
- Em Desenvolvimento, nada chega de quem não tem função no app. Publicar (Live) é obrigatório.
- A Meta testa a URL na hora de salvar: o app precisa estar no ar antes.
