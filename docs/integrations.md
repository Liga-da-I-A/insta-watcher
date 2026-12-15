# Apify e OpenRouter pelo painel

A análise de concorrentes usa o **Apify** (coleta dos perfis) e o **OpenRouter** (classificação dos posts e relatório). A resposta com I.A. no Chat também usa o OpenRouter. Os dois são opcionais e pagos por uso, na conta de quem instalou.

Há três jeitos de ligar cada um, e o mais recente vale:

| Jeito | Onde | Quando usar |
|---|---|---|
| **Botão "Conectar com..."** | Configurações › Serviços opcionais | o padrão: entra com a sua conta, sem copiar chave |
| Colar a chave no painel | Configurações › Serviços opcionais › "Prefiro colar uma chave" | se o login falhar, ou para usar uma chave específica |
| `APIFY_TOKEN` e `OPENROUTER_API_KEY` no `.env` | `./scripts/setup.sh` | instalação sem painel, ou chave gerenciada fora |

A chave conectada no painel fica guardada **criptografada** no banco (AES-256-GCM, com a `ENCRYPTION_KEY`, como o token do Instagram), vale na hora, sem reiniciar, e passa na frente da do `.env`. "Desconectar" apaga a do painel; se houver chave no `.env`, ela volta a valer. O `./scripts/iw doctor` diz de onde vem cada uma.

## Como funciona cada login

Os dois usam OAuth com **PKCE**: o painel guarda o `state` e o verificador num cookie `httpOnly` de 10 minutos e só manda à API o desafio (SHA-256). Sem o verificador, um código interceptado não vale nada. O navegador só é mandado para a página de login do próprio serviço.

**Apify.** O Apify registra o app sozinho, na primeira vez, para o endereço de retorno daquela instalação (registro dinâmico, RFC 7591): não há cadastro de desenvolvedor. O escopo pedido é `full_api_access`, o mesmo de um token pessoal. O token do login dura pouco e é renovado sozinho com o refresh token, antes de vencer ou depois de um 401. Se a renovação falhar, aparece no Diagnóstico e basta conectar de novo.

**OpenRouter.** O login devolve uma chave de API comum, da sua conta, que não vence. Ela aparece em openrouter.ai › Keys; para cortar o acesso, apague-a por lá e clique em "Desconectar" aqui.

## Endereços de retorno

O painel monta o endereço a partir do endereço que o navegador usou:

- `https://SEU_ENDERECO/api/integrations/apify/callback`
- `https://SEU_ENDERECO/api/integrations/openrouter/callback`

Nada precisa ser cadastrado antes (diferente do app da Meta). Funciona também no modo local, em `http://localhost:8080`: os dois serviços aceitam `localhost` como retorno.

## Arquivos

- `backend/app/integrations.py`: clientes vivos, logins, renovação, armazenamento.
- `backend/app/routers/integrations.py`: `GET /api/v1/integrations`, `POST .../{provider}/login/start`, `POST .../{provider}/login/exchange`, `PUT .../{provider}/key`, `DELETE .../{provider}`.
- `frontend/lib/integration-login.ts` e `frontend/app/api/integrations/[provider]/`: cookie, PKCE e redirecionamentos.
- Tabelas `integration` e `oauth_client` (migração `0011`).
