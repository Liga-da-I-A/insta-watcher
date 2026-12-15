# Numa VPS, com um agente por SSH

O caminho completo para colocar o insta-watcher no ar numa VPS: comentário que vira DM, Chat no direct e Agenda publicando, 24 horas, com endereço próprio e HTTPS. Quem instala é um agente de código (Claude Code, Codex, Cursor) rodando **no seu computador** e entrando na VPS por SSH. Você aprova cada comando e digita os segredos no seu terminal.

Inclui a blindagem da VPS (passo 6), que não é opcional. Só quer métricas, concorrência e o MCP? Comece pelo computador (`docs/local.md`). O app da Meta é o mesmo nos dois casos.

## O que você precisa

- **Uma VPS com Ubuntu** (22.04 ou 24.04) e **2 GB de memória**. Com 1 GB, a montagem da imagem do painel pode faltar memória. Qualquer provedor serve; o preço muda, confira no dia.
- **Um domínio** em que você consiga criar um registro DNS (ex.: `insta.seudominio.com`). Sem domínio, use `insta.IP-COM-HIFENS.sslip.io` (ex.: para o IP `203.0.113.10`, `insta.203-0-113-10.sslip.io`), que já aponta para o IP e tem HTTPS.
- **No seu computador:** um terminal com `ssh` (macOS, Linux ou o Git Bash no Windows) e o agente de código.
- **Conta profissional no Instagram**, uma conta no Facebook e **uma segunda conta do Instagram** para testar no fim.

A VPS já tem outro site nas portas 80/443? Então o modo é `proxy`, não `domain` (`docs/deploy.md`). O agente detecta isso no passo 4.

## 1. A chave SSH (no seu computador)

Uma chave só para esta VPS. O agente usa a chave pelo seu terminal e **nunca lê o arquivo**.

```sh
ssh-keygen -t ed25519 -f ~/.ssh/vps_insta -C "insta-watcher"
```

Gera dois arquivos: `vps_insta` (privada, nunca sai do seu computador, nunca vai para chat) e `vps_insta.pub` (pública, pode mostrar). Deixar a chave sem senha permite que o agente a use sem travar; com senha, carregue-a no `ssh-agent` antes de abrir o agente.

## 2. Pôr a chave pública na VPS

- **VPS nova:** no painel do provedor, cole o conteúdo de `~/.ssh/vps_insta.pub` no campo de chave SSH ao criar a máquina (`cat ~/.ssh/vps_insta.pub` mostra).
- **VPS que já existe**, com a senha de root:

  ```sh
  ssh-copy-id -i ~/.ssh/vps_insta.pub root@IP_DA_VPS
  ```

## 3. Um apelido para a VPS

Em `~/.ssh/config` (no Windows, `C:\Users\VOCE\.ssh\config`; crie o arquivo se não existir):

```text
Host minha-vps
  HostName IP_DA_VPS
  User root
  IdentityFile ~/.ssh/vps_insta
```

Teste: `ssh minha-vps` precisa entrar **sem pedir senha**. Saia com `exit`. Daqui em diante, tudo usa o apelido.

Para cortar o acesso da chave um dia: na VPS, apague a linha dela em `~/.ssh/authorized_keys`.

## 4. O DNS

No painel onde está o seu domínio (Registro.br, Cloudflare, o provedor da VPS...), crie um registro **A** com o nome `insta` (ou o que preferir) apontando para o IP da VPS. Na Cloudflare, deixe a nuvem **cinza** (só DNS) para o certificado sair direto na VPS. Confira:

```sh
dig +short insta.seudominio.com     # tem de devolver o IP da VPS
```

Pode levar alguns minutos. Com `sslip.io`, pule este passo.

## 5. O pedido ao agente

Abra o agente numa pasta com este repositório (a do seu computador serve) e peça:

```text
Instala o insta-watcher na VPS que eu acesso com `ssh minha-vps`, no modo domain,
com o domínio insta.seudominio.com. Segue o docs/vps.md e a seção
"Instalando numa VPS por SSH" do AGENTS.md, incluindo a blindagem.
Me mostra cada comando antes de rodar.
Quando precisar de segredo, me diz o comando que eu rodo no meu terminal.
```

O agente prepara a máquina, como root, com a sua aprovação a cada comando:

```sh
ssh minha-vps 'uname -a; free -h; df -h /; ss -ltnp'                    # confere a máquina e as portas
ssh minha-vps 'apt-get update && apt-get install -y git ufw fail2ban python3-systemd unattended-upgrades'
ssh minha-vps 'command -v docker || curl -fsSL https://get.docker.com | sh'
ssh minha-vps 'ufw allow 22/tcp && ufw allow 80/tcp && ufw allow 443/tcp && ufw --force enable'
```

Se as portas 80 ou 443 já estiverem ocupadas, ele para e propõe o modo `proxy`. Se o provedor tem firewall próprio no painel, libere lá também as portas 22, 80 e 443.

## 6. Blindar a VPS (obrigatório)

Uma VPS nova recebe tentativas de login de robôs em minutos. Antes de instalar, o agente tira o root e a senha do caminho. A ordem importa: **só se desliga o root depois de testar o usuário novo**, senão você fica trancado do lado de fora.

**6.1 · Um usuário para o dia a dia** (`deploy`, com a mesma chave), e a pasta do app dele:

```sh
ssh minha-vps 'adduser --disabled-password --gecos "" deploy \
  && usermod -aG sudo,docker deploy \
  && install -d -m 700 -o deploy -g deploy /home/deploy/.ssh \
  && install -m 600 -o deploy -g deploy /root/.ssh/authorized_keys /home/deploy/.ssh/authorized_keys \
  && echo "deploy ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/90-deploy && chmod 440 /etc/sudoers.d/90-deploy \
  && install -d -o deploy -g deploy /opt/insta-watcher'
```

O `deploy` entra só por chave (não tem senha). Estar no grupo `docker` equivale a ter root: a chave dele continua sendo a coisa mais importante de proteger.

**6.2 · Você testa, numa segunda janela do terminal:**

```sh
ssh -i ~/.ssh/vps_insta deploy@IP_DA_VPS 'whoami; sudo -n true && echo sudo-ok; docker ps >/dev/null && echo docker-ok'
```

Tem de mostrar `deploy`, `sudo-ok` e `docker-ok`. Aí troque no `~/.ssh/config` a linha `User root` por `User deploy`. Daqui em diante, `ssh minha-vps` entra como `deploy`.

**6.3 · Fechar a porta do root e da senha:**

```sh
ssh minha-vps 'printf "PermitRootLogin no\nPasswordAuthentication no\nKbdInteractiveAuthentication no\nPubkeyAuthentication yes\nMaxAuthTries 3\n" \
  | sudo tee /etc/ssh/sshd_config.d/00-insta-watcher.conf >/dev/null \
  && sudo sshd -t && sudo systemctl reload ssh'
```

O nome começa com `00` de propósito: no SSH vale a primeira regra lida, e alguns provedores deixam um `50-cloud-init.conf` com `PasswordAuthentication yes`.

**6.4 · Bloquear quem insiste e manter o sistema atualizado:**

```sh
ssh minha-vps 'printf "[sshd]\nenabled = true\nbackend = systemd\nmaxretry = 5\nfindtime = 10m\nbantime = 1h\n" \
  | sudo tee /etc/fail2ban/jail.d/sshd.local >/dev/null \
  && sudo systemctl enable --now fail2ban && sudo systemctl restart fail2ban \
  && echo "unattended-upgrades unattended-upgrades/enable_auto_updates boolean true" | sudo debconf-set-selections \
  && sudo dpkg-reconfigure -f noninteractive unattended-upgrades'
```

**6.5 · Conferir:**

```sh
ssh -i ~/.ssh/vps_insta root@IP_DA_VPS                  # tem de ser recusado (Permission denied)
ssh minha-vps 'sudo sshd -T | grep -E "^(permitrootlogin|passwordauthentication)"'   # no / no
ssh minha-vps 'sudo fail2ban-client status sshd; sudo ufw status'
```

## 7. O app no ar

O agente baixa o repositório, já como `deploy`:

```sh
ssh minha-vps 'git clone https://github.com/Liga-da-I-A/insta-watcher.git /opt/insta-watcher'
```

E o setup é com você, porque ele pede os segredos (o `-t` deixa o setup perguntar com o seu teclado):

```sh
ssh -t minha-vps "cd /opt/insta-watcher && ./scripts/setup.sh --mode domain"
```

Ele pede o domínio, o email de contato (aparece nas páginas de privacidade e termos), os dois segredos e o ID do app da Meta (`docs/meta-setup.md`, passos 1 a 3; pode deixar em branco e rodar de novo depois), as chaves opcionais do OpenRouter e do Apify e a senha do painel. Use uma senha longa e única, guardada no gerenciador de senhas. A primeira vez monta as imagens: alguns minutos, e o gateway compila o Caddy com o módulo de limite por IP.

O agente confere em seguida:

```sh
curl -s https://insta.seudominio.com/health                     # {"status":"ok"}
ssh minha-vps 'cd /opt/insta-watcher && ./scripts/setup.sh --show'   # URLs para a Meta
```

O certificado HTTPS sai sozinho na primeira requisição. Se não sair: DNS ainda não aponta para a VPS, ou as portas 80/443 estão fechadas no firewall do provedor (`ssh minha-vps 'cd /opt/insta-watcher && docker compose logs gateway'`).

### Painel só para os seus IPs (recomendado se o seu IP é fixo)

O painel já pede senha, limita tentativas e bloqueia IP que faz requisições demais. Para fechar mais, só os seus IPs abrem o painel (o webhook, as páginas legais e o `/mcp` continuam abertos para a Meta e para a sua I.A.). No `.env` da VPS:

```sh
ssh minha-vps 'cd /opt/insta-watcher && echo "PANEL_ALLOWED_IPS=SEU_IP OUTRO_IP" >> .env && docker compose up -d gateway'
```

Seu IP aparece em `curl -s https://ifconfig.me`. Se ele muda (internet de casa costuma mudar), não use: você seria barrado. Alternativas para IP que muda: uma VPN pessoal (Tailscale, WireGuard) e liberar só a faixa dela.

## 8. O app da Meta

`docs/meta-setup.md`, passos 1 a 9. Quem já instalou no computador usa o **mesmo app** e só faz o que falta:

1. **Passo 5, pelo botão:** cadastre a URL de retorno `https://insta.seudominio.com/api/instagram/callback` e, no painel, **Configurações › Conectar com o Instagram**. O botão já inscreve a conta nos webhooks (passo 7).
2. **Passo 6:** webhook com a URL de callback e o token de verificação do `--show`, e os campos `comments`, `messages` e `messaging_postbacks` assinados.
3. **Passo 8:** URLs de privacidade, termos e exclusão de dados, e **Publicar** (Live).

## 9. Conferir e testar

```sh
ssh minha-vps 'cd /opt/insta-watcher && ./scripts/iw doctor'    # nenhuma linha XX
```

No painel (`https://insta.seudominio.com`), crie uma campanha com a palavra `teste` num post seu. Da segunda conta, comente `teste`. A DM chega em segundos (pode cair em Solicitações de mensagem) e aparece em **Entregas**.

## Depois

- **Contas com 2FA**: e-mail, Meta (Facebook), provedor da VPS, registro do domínio e GitHub. Quem entra numa dessas entra no seu Instagram ou na sua VPS. Use um app autenticador, não SMS.
- **Backup cifrado**: `ssh -t minha-vps 'cd /opt/insta-watcher && ./scripts/backup.sh'` pede uma senha e grava `backups/*.db.enc`. Guarde a senha do backup e uma cópia do `.env` no gerenciador de senhas, longe da VPS. Para rodar sozinho (cron), `docs/deploy.md`, "Backup".
- **Atualizar:** `ssh minha-vps 'cd /opt/insta-watcher && git pull && docker compose up -d --build && docker compose restart gateway'`.
- **Sair de todas as sessões do painel** (perdeu o notebook, usou um computador de outra pessoa): troque o `SESSION_SECRET` no `.env` por um valor novo (`openssl rand -hex 32`) e rode `docker compose up -d`. Todo mundo é deslogado.
- **Segredo vazou?** `docs/security.md`, "Token e segredos": cada um tem o jeito de trocar.
- **Do computador para a VPS:** não precisa levar o banco. Conecte a conta de novo pelo botão e os insights são lidos outra vez da Meta. Campanhas e fluxos criados no computador, recrie no painel.

## Problemas comuns

| Sintoma | O que fazer |
|---|---|
| `ssh minha-vps` pede senha | A chave pública não está na VPS (passo 2) ou o `IdentityFile` aponta para outro arquivo |
| `Permission denied (publickey)` | Usuário errado no `config` (alguns provedores usam `ubuntu` em vez de `root`) ou a chave não foi cadastrada |
| O agente trava num comando | Ele pediu algo interativo (senha, confirmação). Comandos com segredo são seus, com `ssh -t` |
| Build para no meio com `Killed` | Falta memória: use uma VPS de 2 GB ou crie swap (`fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile`) |
| Certificado não sai | DNS ou portas, ver o passo 6 |
| Porta 80 já em uso | Já existe um proxy nessa VPS: modo `proxy` (`docs/deploy.md`) |
| Fiquei trancado fora depois da blindagem | Use o console web do provedor (acesso de emergência), apague `/etc/ssh/sshd_config.d/00-insta-watcher.conf` e rode `systemctl reload ssh` |
| `ssh` recusado de repente | O fail2ban bloqueou o seu IP por erros seguidos. Espere 1 hora, ou pelo console do provedor: `fail2ban-client set sshd unbanip SEU_IP` |
| Painel responde 403 | `PANEL_ALLOWED_IPS` não tem o seu IP atual. Corrija no `.env` e rode `docker compose up -d gateway` |
| Painel responde 429 | Requisições demais do mesmo IP num minuto. Espere o tempo do `Retry-After`; se for uso normal, aumente `RATE_LIMIT_PANEL` no `.env` |
