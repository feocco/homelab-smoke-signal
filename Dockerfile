FROM python:3.13-alpine

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY pyproject.toml README.md ./
COPY homelab_smoke_signal ./homelab_smoke_signal

RUN python -m pip install --no-cache-dir .

EXPOSE 8095
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD python -c "import os, urllib.request; port=os.environ.get('SERVICE_PORT', '8095'); urllib.request.urlopen('http://127.0.0.1:' + port + '/health', timeout=2).read()"

CMD ["homelab-smoke-signal"]
