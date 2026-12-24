# Ohara's quick tunnel (run.sh): cloudflared, with curl and jq for the script.
# Built from the repository's root (docker-compose*.yml: build), published on ghcr.io (.github/workflows/images.yml).
FROM cloudflare/cloudflared:latest AS cloudflared
FROM alpine:latest
RUN apk add --no-cache curl jq tzdata
COPY --from=cloudflared /usr/local/bin/cloudflared /usr/local/bin/cloudflared
COPY tunnel/run.sh /tunnel/run.sh
CMD ["sh", "/tunnel/run.sh"]
