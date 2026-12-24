# The living-room screen's feed (feed.py): standard library only.
# Built from the repository's root (docker-compose*.yml: build), published on ghcr.io (.github/workflows/images.yml).
FROM python:3-alpine
COPY screen/feed.py /app/
CMD ["python", "-u", "/app/feed.py"]
