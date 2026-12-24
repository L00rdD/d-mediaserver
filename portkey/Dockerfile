# Portkey (portkey.py, its pages and the hub's fonts for the public page): standard library only.
# Built from the repository's root (docker-compose*.yml: build), published on ghcr.io (.github/workflows/images.yml).
FROM python:3-alpine
COPY portkey/portkey.py portkey/builds.py portkey/invites.py portkey/admin.html portkey/landing.html portkey/portkey.svg /app/
COPY home/site/theme/fonts /theme/fonts
CMD ["python", "-u", "/app/portkey.py"]
