# Ohara's gate: Caddy with its Caddyfile.
# Built from the repository's root (docker-compose*.yml: build), published on ghcr.io (.github/workflows/images.yml).
FROM caddy:latest
COPY tunnel/Caddyfile /etc/caddy/Caddyfile
