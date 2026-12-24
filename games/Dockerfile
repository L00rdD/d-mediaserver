# games-share: nginx with its directory index of the games folder.
# Built from the repository's root (docker-compose*.yml: build), published on ghcr.io (.github/workflows/images.yml).
FROM nginx:alpine
COPY games/nginx.conf /etc/nginx/conf.d/default.conf
