---
description: Install and configure insta-watcher end to end (Docker, .env, Meta app, token, webhooks)
---

You are setting up insta-watcher for the person in this session. Follow `AGENTS.md`, section
"Setup assistido por agente", step by step. Summary:

1. Read `docs/deploy.md` and `docs/meta-setup.md` before acting. If `docker` or `git` is
   missing, offer to install them first (`AGENTS.md`, step 2). If the target is a VPS reached
   over SSH, also read `docs/vps.md` and follow "Instalando numa VPS por SSH" in `AGENTS.md`:
   every remote command is `ssh ALIAS '...'`, the setup with secrets is run by the person with
   `ssh -t`, and you never read the private key.
2. Ask the person only what you cannot find out: where it will run (a server with a domain,
   a server with an existing reverse proxy, their own computer through a tunnel, or local
   only), the domain if any, and the public contact email. If they only want metrics,
   competitors and the MCP, recommend the local mode and follow `docs/local.md`: no server,
   no domain, no webhook, the Meta app stays in Development. Talk to them in their language
   (Portuguese for this project's users). Check the machine yourself:
   `docker info`, `docker compose version`, open ports, existing proxies (`docker ps`).
3. Never ask for a secret in the chat (Meta app secrets, the Instagram token, API keys, the
   dashboard password). Ask the person to run, in their own terminal:
   `./scripts/setup.sh --mode <mode>` for the setup prompts, and
   `./scripts/iw set-token` for the Instagram token. If they paste a secret here anyway,
   tell them to rotate it.
4. Walk them through `docs/meta-setup.md` one step at a time, giving the exact values to
   paste, which `./scripts/setup.sh --show` prints (callback URL, verify token, legal URLs).
   In the local mode, only steps 1 to 5 ("Colando o token"), in the order of `docs/local.md`.
   Wait for the person to confirm each step before the next one.
5. Finish with `./scripts/iw doctor` and fix every line marked `XX` before saying it is
   done. Then suggest the end-to-end test: comment a keyword from another account. In the
   local mode: Insights > Atualizar agora in the dashboard, and offer to connect the MCP.

$ARGUMENTS
