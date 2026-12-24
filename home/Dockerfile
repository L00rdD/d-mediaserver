# The home page: Caddy with its Caddyfile and the site.
# Built from the repository's root (docker-compose*.yml: build), published on ghcr.io (.github/workflows/images.yml).
FROM caddy:latest
COPY home/Caddyfile /etc/caddy/Caddyfile
COPY home/site /srv
