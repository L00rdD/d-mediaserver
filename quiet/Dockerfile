# The quiet service (quiet.py): standard library only.
# Built from the repository's root (docker-compose*.yml: build), published on ghcr.io (.github/workflows/images.yml).
FROM python:3-alpine
COPY quiet/quiet.py /app/
CMD ["python", "-u", "/app/quiet.py"]
