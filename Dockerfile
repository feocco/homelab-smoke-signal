FROM python:3.13-alpine

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY pyproject.toml README.md ./
COPY homelab_smoke_signal ./homelab_smoke_signal

RUN python -m pip install --no-cache-dir .

EXPOSE 8095
CMD ["homelab-smoke-signal"]
