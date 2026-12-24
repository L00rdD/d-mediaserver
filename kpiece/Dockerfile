# The One Piece watcher (watch.py): standard library only.
# Built from the repository's root (docker-compose*.yml: build), published on ghcr.io (.github/workflows/images.yml).
FROM python:3-alpine
COPY kpiece/watch.py /app/
CMD ["python", "-u", "/app/watch.py"]
