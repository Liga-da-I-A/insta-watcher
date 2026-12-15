# Segurança

O sistema guarda um token que manda mensagem em nome da sua conta, recebe eventos de um endpoint público e mostra dados de terceiros (comentários, usernames) em um painel e, se ligado, a um assistente de I.A. pelo MCP. Os riscos grandes são vazamento do token, endpoint de admin exposto, envio duplicado ou em massa por bug, e tratamento descuidado de dados pessoais.

## Prioridades

P0 antes do primeiro uso real. P1 antes de publicar o repositório.

| # | Foco | Prioridade |
|---|---|---|
| 1 | Token do Instagram e segredos fora de log, de repositório e de query string | P0 |
| 2 | Autenticidade do webhook (assinatura sobre corpo bruto, tempo constante) | P0 |
| 3 | Superfície de admin: token forte, só o BFF chama, nada de OpenAPI público | P0 |
| 4 | Idempotência e envio ambíguo (não duplicar DM) | P0 |
| 5 | Auth do dashboard: hash, cookie seguro, limite de tentativas, CSRF | P0 |
| 6 | Containers e servidor endurecidos, backup protegido | P0 |
| 7 | Dados pessoais: retenção, exclusão, anonimização | P1 |
| 8 | Validação de entrada, links rastreados, CSV, XSS | P0 |
| 9 | Cadeia de suprimentos e CI (segredos, dependências) | P1 |
| 10 | Defaults seguros para quem hospedar o seu | P1 |
| 11 | Servidor MCP: token próprio, escopo sem envio de mensagem | P0 |
| 12 | Gateway: limite por IP, painel fechado por IP, IP do cliente não forjável | P0 |
| 13 | Contas de quem hospeda: 2FA em e-mail, Meta, provedor, domínio e GitHub | P0 |

## 1. Token e segredos

- Token do Instagram criptografado em repouso com AES-256-GCM. Chave em `ENCRYPTION_KEY`, 32 bytes. A API nunca devolve o token.
- Chamadas à Meta enviam o token em `Authorization: Bearer`. Se alguma chamada precisar de token na query (o refresh costuma usar), a mensagem de erro e o log removem a query string antes de gravar. O OpenReply faz isso e vale copiar.
- Nenhum segredo com valor padrão. A aplicação recusa subir se `ENCRYPTION_KEY`, `API_ADMIN_TOKEN`, `WEBHOOK_VERIFY_TOKEN`, `CLICK_HASH_SALT` ou os segredos do app estiverem ausentes, curtos ou iguais ao exemplo.
- `.env` no `.gitignore`. Varredura de segredo (gitleaks) em pre-commit e no CI.
- Segredo que apareceu em lugar que pode ter log (chat, issue, screenshot, terminal compartilhado) é rotacionado: segredo do app no console da Meta, token regenerado, `API_ADMIN_TOKEN` e `SESSION_SECRET` trocados, `MCP_TOKEN` com `./scripts/setup.sh --rotate-mcp-token`.
- Perder a `ENCRYPTION_KEY` custa colar o token de novo. Guarde a chave no gerenciador de senhas.

### Manuseio no dia a dia

- Segredo nunca é colado em chat (inclusive com assistentes de I.A.), issue, print ou terminal compartilhado. Se acontecer, rotacione.
- Segredos gerados pela própria instância (`ENCRYPTION_KEY`, `API_ADMIN_TOKEN`, `WEBHOOK_VERIFY_TOKEN`, `CLICK_HASH_SALT`, `SESSION_SECRET`, `MCP_TOKEN`) são criados pelo `scripts/setup.sh` (`openssl rand -hex`) na própria máquina e ficam no `.env`. Guarde uma cópia no gerenciador de senhas.
- O `.env` fica na raiz do repositório, com `chmod 600` (o script já aplica), e está no `.gitignore`. Num servidor compartilhado, só o usuário que roda o Docker deve ler essa pasta.
- O token do Instagram entra pelo painel ou pela CLI com leitura sem eco (`getpass`). Nunca como argumento de linha de comando, porque fica no histórico do shell e na lista de processos.
- Pelo botão "Conectar com o Instagram" (OAuth), o token nem passa pelo navegador: o Instagram devolve um código de uso único, e a API troca esse código por token usando o segredo do app, que só ela tem. O painel cria um `state` aleatório de 32 bytes num cookie `HttpOnly` (`__Host-` em produção, 10 minutos, uso único) e recusa a volta cujo `state` não bata, o que impede alguém de ligar a conta dele à sua instalação. As duas rotas exigem sessão do painel. O painel só redireciona para `https://www.instagram.com/oauth/authorize`, e a URL de retorno é fixa (`/api/instagram/callback`), com https fora de `localhost`.
- O hook `.githooks/pre-commit` roda gitleaks e falha fechado: sem gitleaks instalado, não há commit. Ative com `git config core.hooksPath .githooks`.

## 2. Webhook

- Valide `X-Hub-Signature-256` com HMAC-SHA256 sobre o corpo bruto, antes de parsear JSON. Use `hmac.compare_digest`. Aceite os dois segredos do app.
- Compare o verify token em tempo constante. O OpenReply usa `===` nessa comparação, e aqui não.
- Limite o tamanho do corpo e responda 200 só depois de gravar.
- Assinatura não impede replay. A proteção contra replay é a idempotência (`UNIQUE(campaign_id, source_id)` e `postback_receipt.mid`).
- Em falha de assinatura, registre só tamanho e presença do cabeçalho. Não grave pedaço do corpo, porque pode ter comentário de terceiros.
- Rate limit no `/webhook` deve ser folgado. Bloquear a Meta por engano derruba a automação.
- `/media/*` (imagens e vídeos da Agenda para a Meta baixar) responde só com o token aleatório de 256 bits do arquivo, com a extensão do tipo guardado, e só durante a publicação. O nome do arquivo no disco é esse token, gerado pelo servidor: nunca vem de fora. Os uploads passam pelo painel com sessão. Imagem: até 9 MB no gateway e 8 MB no BFF, que manda `image/jpeg` para a API em vez de repassar o tipo do navegador. Vídeo: só `/api/bff/api/v1/schedule/videos` aceita até 320 MB no gateway; o BFF repassa em fluxo com `application/octet-stream`, corta acima de 300 MB e confere sessão e origem (essa rota fica fora do `proxy.ts`, que copiaria o corpo para a memória); a API reconhece o tipo pelo próprio arquivo e para o upload nos primeiros bytes se não for MP4/MOV.

## 3. Superfície de admin

- `API_ADMIN_TOKEN` com pelo menos 32 bytes aleatórios, comparado em tempo constante.
- Quem chama é o servidor do Next.js. O token nunca vai ao navegador nem a variável `NEXT_PUBLIC`.
- Com o painel em container, `/api/v1` nem chega ao gateway: só o painel, na rede interna, fala com ela. Com o painel na Vercel (`ADMIN_API_HANDLER`), ela fica pública atrás do token. A Vercel não tem IP de saída fixo no plano comum, então as compensações são token forte e, se quiser mais, `/api/v1` atrás de Cloudflare Access ou de uma VPN mesh.
- `/docs`, `/redoc` e `/openapi.json` desligados em produção. O frontend gera os tipos com `python -m app.export_openapi`, sem servidor.
- Erros de validação da API devolvem campo, mensagem e tipo, nunca o valor recebido, porque ele pode ser um token.
- Com o painel em container, `/api/v1` não chega ao gateway. Com o painel na Vercel, ela passa pelo limite por IP do gateway (seção 12), além do token de 32 bytes. Limite por token ainda não existe.
- O painel só aceita `API_BASE_URL` com `https` em produção, para o token de admin nunca trafegar em claro. A exceção é um nome de serviço sem ponto (`http://api:8000`), que só existe na rede interna do Docker. Redirecionamentos da API não são seguidos, e a rota do BFF só repassa `/api/v1` (sem `login-throttle`).
- A CSP do painel (`proxy.ts`) usa nonce por request, sem `unsafe-inline` nem `unsafe-eval` em produção, e libera imagens apenas de `self` e do CDN do Instagram. O formulário de login usa `method="post"` mesmo sem JavaScript, para a senha nunca ir parar na URL se alguém enviar antes da hidratação.
- `/health` público devolve só `ok`. Detalhes ficam em `/api/v1/status`.

## 4. Envio duplicado e ambíguo

Segurança de conta inclui não mandar DM em dobro, porque isso gera denúncia de spam e pode restringir a conta.

- Idempotência por `UNIQUE(campaign_id, source_id)` antes de criar o job.
- Erro ambíguo (timeout, 5xx, resposta sem `message_id`, código 1) vira `UNCONFIRMED` e não é reenviado sozinho.
- Crash entre chamar a Meta e gravar o resultado resolve para `UNCONFIRMED` no boot, via `send_started_at`.
- Respeitar 750 por hora, a janela de 24h e a regra de uma private reply por comentário. Um bug de laço não pode furar isso, então o limite é checado na camada de envio, não só no agendamento.
- Filtro de eco e de comentário próprio para evitar laço de resposta a si mesmo.
- Interruptor geral de pausa da conta no painel, para parar tudo rápido.

## 5. Dashboard

- Senha de admin com hash argon2. Limite de tentativas com atraso crescente, contado no backend (`/api/v1/login-throttle/*`, tabela `login_attempt`), porque as instâncias da Vercel não compartilham memória. O painel envia um HMAC do IP feito com `SESSION_SECRET`, nunca o IP. Cada cliente tem 3 erros livres. Depois disso, a espera dobra a partir de 1 s, até 15 min. Um contador global faz o mesmo a partir de 20 erros somados, para conter quem distribui tentativas entre muitos IPs. O preço é que um ataque assim também atrasa o login do dono. A CLI continua funcionando nesse caso.
- Cookie de sessão `httpOnly`, `Secure`, `SameSite=Lax`, assinado, 7 dias.
- A sessão não é guardada no servidor: não dá para derrubar uma só. Para sair de todas (notebook perdido, computador de outra pessoa), troque o `SESSION_SECRET` no `.env` (`openssl rand -hex 32`) e rode `docker compose up -d`. Na Vercel, troque a variável lá também.
- Além do atraso por tentativa errada, o gateway limita `POST /api/login` a 10 por minuto por IP, e `PANEL_ALLOWED_IPS` pode fechar o painel para quem não está na lista (seção 12).
- CSRF: checagem de `Origin` em toda mutação, além do `SameSite`.
- Cabeçalhos: CSP restritiva, HSTS, `frame-ancestors 'none'`, `Referrer-Policy`, `X-Content-Type-Options`.
- Variáveis sensíveis na Vercel sem prefixo `NEXT_PUBLIC`. Deploys de preview não recebem as variáveis de produção, ou ficam atrás de proteção de deploy.

### Follow gate

- O convite nunca leva o link e nunca cai para texto: se a Meta recusar o botão, a entrega falha, em vez de mandar o link sem passar pelo gate.
- Só vale um payload exatamente no formato `bw:gate:<número>`. A Meta assina o webhook, e o payload só existe em botões que nós enviamos.
- Cada toque é registrado uma vez (`postback_receipt`), só conta o de quem recebeu o convite, e há um teto de 5 toques por entrega, para ninguém usar o gate como gerador de chamadas à Meta.
- Quando a Meta não consegue dizer se a pessoa segue, o link é liberado. É uma escolha de produto, e o custo é um não seguidor ocasional receber o link sem seguir.
- O ID de quem tocou (`gate_user_id`) é dado pessoal e é anonimizado junto com o texto do comentário.

## 6. Containers e servidor

- Containers como usuário não root, sistema de arquivos somente leitura exceto `/data` e `/tmp`, sem capabilities extras, limites de memória e PIDs.
- A API não publica porta: só o gateway. Nos modos proxy, túnel e local, o gateway escuta só em `127.0.0.1`.
- Numa VPS, a blindagem é passo obrigatório da instalação (`docs/vps.md`, passo 6, e o roteiro do agente no `AGENTS.md`): usuário sem root com chave, `PermitRootLogin no` e `PasswordAuthentication no` num arquivo `00-` (no SSH vale a primeira regra lida), fail2ban no `sshd`, `unattended-upgrades`, firewall com 22, 80 e 443. O agente que instala por SSH nunca lê a chave privada e não desliga o root antes de a pessoa testar o usuário novo.
- Imagem com versão fixa e varredura (Trivy). Dependências travadas em `uv.lock` e `pnpm-lock.yaml`.
- Backup do SQLite inclui token criptografado e dados pessoais. O `scripts/backup.sh` cifra por padrão (AES-256, senha por PBKDF2 com 600 mil rodadas, `openssl`), sem gravar a cópia em claro no disco; a senha vai ao `openssl` por descritor de arquivo, nunca como argumento. Guarde a senha separada do backup, o backup fora do servidor, e teste a restauração (`--decrypt`).
- `--proxy-headers` confia no `X-Forwarded-For` de quem está na rede interna (o gateway e o painel). O Caddy só repassa um `X-Forwarded-For` recebido se a conexão veio de `TRUSTED_PROXIES`; de qualquer outro, ele escreve o IP real de quem chegou. Com domínio próprio, ninguém de fora está nessa lista (seção 12).

## 7. Dados pessoais (LGPD)

Comentário, username e ID de pessoa são dados pessoais. Quem hospeda é o controlador. Isto é orientação técnica, não parecer jurídico.

- Retenção configurável com padrões em `docs/data-model.md`, e anonimização depois do prazo.
- Página de exclusão de dados com instrução clara e rota administrativa que apaga ou anonimiza por `actor_id`.
- Política de privacidade e termos prontos como modelo para o projeto, que cada instância adapta.
- Minimizar: não guardar o payload bruto além de 7 dias, não guardar IP em claro. IP com hash e sal continua sendo dado pseudonimizado, não anônimo.
- Backups e exportações seguem a mesma retenção.
- Imagens e vídeos da Agenda podem mostrar pessoas. Saem do disco 7 dias depois de publicados (os que nunca entraram num post, e os `.part` de uploads interrompidos, em 24 h). A imagem perde os metadados (EXIF com GPS, XMP, IPTC) no navegador e de novo na API. O vídeo vai como está: os metadados do arquivo (que podem ter a localização da gravação) não são tirados, porque isso pediria reescrever o MP4.

## 8. Entrada e saída

- SQL só pelo SQLAlchemy com parâmetros.
- Texto de comentário e username são não confiáveis em qualquer tela. Sem `dangerouslySetInnerHTML`.
- `{username}` é substituição simples de string, nunca avaliação de template.
- URLs de destino de link rastreado: só `https`, host válido, sem credenciais na URL, sem `javascript:` ou `data:`. O backend não faz requisição a essas URLs, então não há SSRF por aí.
- O cliente HTTP da Meta usa uma lista fixa de hosts (`graph.instagram.com`, e `graph.facebook.com` se necessário).
- Apify (`api.apify.com`) e OpenRouter (`openrouter.ai`) também têm host fixo. As chaves vão só no header `Authorization`, nunca na URL, e as mensagens de erro guardadas trazem status e o texto do serviço, nunca a chave. `APIFY_TOKEN` e `OPENROUTER_API_KEY` ausentes ou vazias desligam o módulo; chave curta demais impede a API de subir. Conectadas pelo painel (botão ou chave colada, `docs/integrations.md`), as chaves ficam no banco cifradas com AES-256-GCM e dado associado próprio de cada serviço; os logins usam PKCE com o verificador num cookie `httpOnly`, e o painel só redireciona para a página de login do próprio serviço.
- Respostas da I.A. no direct: a mensagem da pessoa é texto não confiável e pode tentar instruir o modelo. O modelo não tem ferramenta nem acesso a nada além da persona, da base de conhecimento, da lista de fluxos e das últimas 12 mensagens, então o pior caso é uma resposta errada ou o vazamento do que já está na base (não ponha ali nada que não diria em público). A resposta sai como texto simples, cortada em 600 caracteres. A I.A. vem desligada, tem limite por pessoa e por hora, passa para o dono quando não sabe ou quando a resposta não pôde ser lida, e para de responder a pessoa quando o dono responde. O texto recente da conversa vai para o OpenRouter e para o provedor do modelo; a política de privacidade diz isso.
- Payloads de botões de resposta rápida chegam do cliente: só `bwf:{fluxo}:{passo}:{opção}` com fluxo ativo, passo existente e opção no intervalo é aceito. Qualquer outro vira texto comum.
- O eco de uma mensagem que não foi nossa pausa a automação para a pessoa (padrão ligado). Um eco nosso confundido com manual só pausa o bot, nunca faz enviar nada.
- Legendas e bios de concorrentes são texto de terceiros: entram no prompt do relatório como dados JSON, e a resposta do modelo é validada contra um schema e mostrada como texto, sem HTML. Uma legenda pode tentar instruir o modelo (prompt injection); o pior efeito é um relatório ruim, porque o modelo não tem ferramenta nem acesso a nada além do que recebeu.
- Redirecionamento do `/r/{slug}` vai só para o destino salvo, sem parâmetro de URL controlado por quem clica.
- CSV neutraliza células iniciadas em `=`, `+`, `-`, `@`.
- Limites de tamanho em todo campo de campanha (mensagem, palavras, rótulos).

## 9. Cadeia de suprimentos e CI

- CI em `.github/workflows/ci.yml`: lint, tipos e testes do backend e do frontend; gitleaks em todo o histórico; `pip-audit` sobre as versões travadas e `pnpm audit` das dependências de produção; e o `caddy validate` do Caddyfile na imagem do gateway. Actions fixadas por SHA, permissão só de leitura.
- Dependabot (`.github/dependabot.yml`) semanal para Python, npm, imagens Docker e Actions. `typescript` e `eslint` fixados de propósito ficam fora das atualizações maiores.
- O Caddy e o módulo de limite do gateway são fixados à mão em `deploy/gateway/Dockerfile` (versão e commit).
- CodeQL: ainda não ligado. Pode ser ativado nas configurações do repositório (Code scanning, setup padrão).
- Revisão manual de qualquer PR que toque auth, criptografia, assinatura ou cliente da Meta.

## 10. Defaults seguros para quem hospedar

- Nenhuma credencial padrão, nenhum segredo de exemplo funcional.
- Aplicação não inicia com configuração insegura e explica o motivo no log.
- `SECURITY.md` com canal privado de reporte.
- README deixa claro que cada instância usa o próprio app na Meta, e que as regras da Meta e do Instagram valem para quem usa.

## 11. Servidor MCP

`/mcp` deixa um assistente de I.A. ler os dados e gerenciar as automações (`docs/mcp.md`). É uma segunda porta de admin, então tem as mesmas exigências da primeira, mais algumas.

| Ameaça | Controle |
|---|---|
| Alguém de fora chama `/mcp` | `MCP_TOKEN` obrigatório, 64 caracteres hex, com as regras de força dos outros segredos (a API não sobe com valor fraco ou de exemplo, e não há fallback no código). Comparação em tempo constante (`hmac.compare_digest`). Sem token ou errado: 401 de corpo vazio. Sem `MCP_TOKEN` no servidor, a rota não existe (404) |
| O token vaza | Dá acesso total às automações, nunca ao token do Instagram nem aos outros segredos. Rotação com `./scripts/setup.sh --rotate-mcp-token`, que vale quando a API reinicia. O `--show` mostra só a URL; o token sai apenas em `./scripts/iw mcp-token`, que recusa imprimir fora de um terminal. Não vai para log (redação de `Bearer`) nem para o container do painel |
| Token em texto puro trafegando | Só pelo gateway com HTTPS. HTTP puro apenas em `localhost` |
| O assistente manda mensagem em nome da conta | Nenhuma ferramenta envia DM, private reply ou resposta a comentário: o módulo não usa o cliente da Meta nem o outbox do Chat, e um teste confere a lista fechada de ferramentas. Quem envia é a automação |
| O assistente liga uma campanha ruim (palavra genérica em qualquer post) | Campanha criada pelo MCP nasce pausada. Validação idêntica à do painel (`app/campaigns.py`). Não há ferramenta de apagar campanha nem de mexer na pausa geral, que continua sendo o freio de emergência no painel |
| Prompt injection por texto de terceiros (legenda, comentário, mensagem no direct) lido pelo assistente | O escopo acima limita o pior caso. As descrições das ferramentas marcam o que é dado pessoal. Confira ações de escrita antes de aprovar |
| Dados pessoais saindo para o provedor do assistente | Entregas vão sem o texto do comentário. Conversas vão com texto, só sob pedido (`get_conversation`) e com limite de mensagens. Quem liga o MCP decide qual assistente usa; a política de privacidade da instalação deve mencioná-lo se for usado com dados de terceiros |
| SSRF pela agenda | O MCP só agenda imagens já enviadas pelo painel (ids de `media_asset`). Nenhuma ferramenta baixa URL |
| Corpo gigante ou conexão presa | 256 KB no SDK, 1 MB no gateway. Modo sem estado com respostas JSON: `GET /mcp` dá 405, nada fica aberto |
| DNS rebinding | A checagem de `Host`/`Origin` do SDK fica desligada porque toda requisição precisa do token, que uma página maliciosa não tem |
| Rastrear o que o assistente fez | Toda escrita gera evento operacional com origem `MCP`, só com ids e estados |
| Chamadas em massa | Limite por IP no gateway: 120 por minuto (`RATE_LIMIT_MCP`), 429 acima disso |

Fica para depois: OAuth (para clientes que não aceitam cabeçalho fixo e para tokens com escopo e validade), limite por token e um token só de leitura.

## 12. Gateway

O gateway é a única porta da instalação. Ele é o Caddy com o módulo `caddy-ratelimit` (`deploy/gateway/Dockerfile`, versão e commit fixados) e a configuração em `deploy/Caddyfile`.

| Ameaça | Controle |
|---|---|
| Robô tentando senha do painel | `POST /api/login`: 10 por minuto por IP no gateway, mais o atraso crescente por erro contado na API (seção 5) |
| Varredura e requisições em massa | Limite por IP e por tipo de rota (painel 600/min, `/mcp` 120, rotas públicas 300, webhook 1200), 429 com `Retry-After`. Valores no `.env` (`RATE_LIMIT_*`, `docs/deploy.md`) |
| Bloquear a Meta por engano | O limite do `/webhook` é folgado e separado do resto; a idempotência protege contra repetição |
| Painel exposto a qualquer um | `PANEL_ALLOWED_IPS` (opcional): fora da lista, 403 no painel e no login. Webhook, páginas legais, `/media` e `/mcp` continuam abertos. Não vale para o painel na Vercel, que não passa pelo gateway |
| Forjar o IP com `X-Forwarded-For` para fugir do limite ou entrar na lista | O IP vem da conexão; o cabeçalho só é aceito de `TRUSTED_PROXIES`. Com domínio próprio, só `127.0.0.1/32`. Atrás de proxy ou túnel, as faixas privadas, porque ali o gateway escuta só em `127.0.0.1` |
| Corpo gigante | Limite por rota: 1 MB no geral, 9 MB na imagem, 320 MB no vídeo |
| Rotas internas expostas | Só o painel, `/webhook`, `/mcp`, `/media/*` e as páginas legais passam. `/api/v1` responde 404 (exceto com o painel na Vercel) e `/docs` também |

Limites conhecidos:
- O contador vive na memória do Caddy: zera quando o gateway reinicia.
- Com domínio próprio e cliente em IPv6, o Docker pode entregar a conexão com o IP da própria rede dele; esses clientes dividem um contador, e ficam fora de `PANEL_ALLOWED_IPS` (falha fechada).
- Não segura ataque distribuído de volume (DDoS). Para isso, uma camada na frente (proxy da Cloudflare).

## 13. Contas de quem hospeda

O elo mais fraco costuma ser a conta, não o código. Quem entra no e-mail recupera a senha de tudo; quem entra na Meta mexe no app; quem entra no provedor abre o console da VPS.

- 2FA por aplicativo autenticador (não SMS) em: e-mail, Facebook/Meta, provedor da VPS, registro do domínio (e Cloudflare, se usar) e GitHub.
- Senha do painel longa e única, no gerenciador de senhas, junto com a senha do backup e uma cópia do `.env`.
- Chave SSH só para a VPS do insta-watcher. Para cortar um acesso, apague a linha em `~/.ssh/authorized_keys`.

## Checklist antes de publicar o repositório

- [ ] Histórico do git sem segredo, sem payload real de webhook, sem screenshot com token
- [ ] `.env.example` só com placeholders
- [ ] Todos os testes obrigatórios de `AGENTS.md` passando
- [ ] Gitleaks e auditoria de dependências limpos
- [ ] Container rodando como não root, com volume único
- [ ] `/docs` e `/openapi.json` desligados no deploy de exemplo
- [ ] Páginas de privacidade, termos e exclusão revisadas
- [ ] `SECURITY.md` com contato real
- [ ] Licença escolhida
- [ ] Revisão de segurança independente do fluxo de assinatura, auth e criptografia
