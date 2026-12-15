# The gateway: Caddy with the rate limit module (github.com/mholt/caddy-ratelimit), which the
# official image does not ship. Versions are pinned: update both lines together and run
# `docker compose build gateway && docker compose up -d gateway`.
ARG CADDY_VERSION=2.11.9
FROM caddy:${CADDY_VERSION}-builder-alpine AS build
RUN xcaddy build \
    --with github.com/mholt/caddy-ratelimit@5625512f24f6f59d6f64fb3aafe5eecff0b286db

FROM caddy:${CADDY_VERSION}-alpine
COPY --from=build /usr/bin/caddy /usr/bin/caddy
