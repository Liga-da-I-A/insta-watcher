# Numa VPS, com um agente por SSH

O caminho completo para colocar o insta-watcher no ar numa VPS: comentário que vira DM, Chat no direct e Agenda publicando, 24 horas, com endereço próprio e HTTPS. Quem instala é um agente de código (Claude Code, Codex, Cursor) rodando **no seu computador** e entrando na VPS por SSH. Você aprova cada comando e digita os segredos no seu terminal.

Só quer métricas, concorrência e o MCP? Comece pelo computador (`docs/local.md`). O app da Meta é o mesmo nos dois casos.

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
"Instalando numa VPS por SSH" do AGENTS.md. Me mostra cada comando antes de rodar.
Quando precisar de segredo, me diz o comando que eu rodo no meu terminal.
```

O agente faz, com a sua aprovação a cada comando:

```sh
ssh minha-vps 'uname -a; free -h; df -h /; ss -ltnp'                    # confere a máquina e as portas
ssh minha-vps 'apt-get update && apt-get install -y git ufw'
ssh minha-vps 'command -v docker || curl -fsSL https://get.docker.com | sh'
ssh minha-vps 'ufw allow 22/tcp && ufw allow 80/tcp && ufw allow 443/tcp && ufw --force enable'
ssh minha-vps 'git clone https://github.com/Liga-da-I-A/insta-watcher.git /opt/insta-watcher'
```

Se as portas 80 ou 443 já estiverem ocupadas, ele para e propõe o modo `proxy`. Se o provedor tem firewall próprio no painel, libere lá também as portas 22, 80 e 443.

## 6. O setup, no seu terminal

É o único comando que você roda, porque ele pede os segredos (o `-t` deixa o setup perguntar com o seu teclado):

```sh
ssh -t minha-vps "cd /opt/insta-watcher && ./scripts/setup.sh --mode domain"
```

Ele pede o domínio, o email de contato (aparece nas páginas de privacidade e termos), os dois segredos e o ID do app da Meta (`docs/meta-setup.md`, passos 1 a 3; pode deixar em branco e rodar de novo depois), as chaves opcionais do OpenRouter e do Apify e a senha do painel. A primeira vez monta as imagens (alguns minutos).

O agente confere em seguida:

```sh
curl -s https://insta.seudominio.com/health                     # {"status":"ok"}
ssh minha-vps 'cd /opt/insta-watcher && ./scripts/setup.sh --show'   # URLs para a Meta
```

O certificado HTTPS sai sozinho na primeira requisição. Se não sair: DNS ainda não aponta para a VPS, ou as portas 80/443 estão fechadas no firewall do provedor (`ssh minha-vps 'cd /opt/insta-watcher && docker compose logs gateway'`).

## 7. O app da Meta

`docs/meta-setup.md`, passos 1 a 9. Quem já instalou no computador usa o **mesmo app** e só faz o que falta:

1. **Passo 5, pelo botão:** cadastre a URL de retorno `https://insta.seudominio.com/api/instagram/callback` e, no painel, **Configurações › Conectar com o Instagram**. O botão já inscreve a conta nos webhooks (passo 7).
2. **Passo 6:** webhook com a URL de callback e o token de verificação do `--show`, e os campos `comments`, `messages` e `messaging_postbacks` assinados.
3. **Passo 8:** URLs de privacidade, termos e exclusão de dados, e **Publicar** (Live).

## 8. Conferir e testar

```sh
ssh minha-vps 'cd /opt/insta-watcher && ./scripts/iw doctor'    # nenhuma linha XX
```

No painel (`https://insta.seudominio.com`), crie uma campanha com a palavra `teste` num post seu. Da segunda conta, comente `teste`. A DM chega em segundos (pode cair em Solicitações de mensagem) e aparece em **Entregas**.

## Depois

- **Endurecer o acesso** (recomendado): usuário sem root, login só por chave e `fail2ban` (`docs/deploy.md`, "Segurança do servidor"). Antes de desligar o login por senha, teste o login por chave numa **segunda janela**, para não ficar trancado do lado de fora.
- **Atualizar:** `ssh minha-vps 'cd /opt/insta-watcher && git pull && docker compose up -d --build && docker compose restart gateway'`.
- **Backup:** `ssh minha-vps 'cd /opt/insta-watcher && ./scripts/backup.sh'` e guarde junto com o `.env`.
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
