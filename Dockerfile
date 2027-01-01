# Imagen del ERP: base fijada por digest, proceso como usuario no-root.
# El codigo llega por el volumen del compose (.:/app); aqui solo va el runtime.
FROM python:3.12-alpine@sha256:c5ba3deef00c7758561a0f03c26f44f10589263d40e732b8748e0d1f38f6dd89

RUN addgroup -S -g 10001 appgroup && adduser -S -u 10001 -G appgroup appuser

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN pip install --no-cache-dir cryptography==45.0.7 pillow==11.3.0

WORKDIR /app
USER appuser

CMD ["python", "server.py"]
