# The devices service (devices.py): standard library only, plus openssl and curl for the
# notifications (push.py: APNs' signed token, HTTP/2).
# Built from the repository's root (docker-compose*.yml: build), published on ghcr.io (.github/workflows/images.yml).
FROM python:3-alpine
RUN apk add --no-cache curl openssl
COPY devices/devices.py devices/push.py /app/
CMD ["python", "-u", "/app/devices.py"]
