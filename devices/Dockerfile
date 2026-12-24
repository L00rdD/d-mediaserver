# The devices service (devices.py): standard library only.
# Built from the repository's root (docker-compose*.yml: build), published on ghcr.io (.github/workflows/images.yml).
FROM python:3-alpine
COPY devices/devices.py /app/
CMD ["python", "-u", "/app/devices.py"]
