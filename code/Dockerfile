# syntax=docker/dockerfile:1

FROM python:3.11-slim AS runtime

ARG APP_UID=10001
ARG APP_GID=10001

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/src \
    HOME=/tmp \
    TMPDIR=/tmp

RUN groupadd --gid "${APP_GID}" app \
    && useradd --uid "${APP_UID}" --gid "${APP_GID}" --no-create-home --shell /usr/sbin/nologin app

WORKDIR /app

COPY backend/requirements.lock backend/pyproject.toml ./
RUN python -m pip install --no-cache-dir -r requirements.lock

COPY backend/src ./src
RUN python -m pip install --no-cache-dir --no-deps .

RUN mkdir -p /data \
    && chown -R "${APP_UID}:${APP_GID}" /data

USER ${APP_UID}:${APP_GID}

EXPOSE 8765

CMD ["purchase-os-mcp"]
