FROM python:3.13-slim AS dependencies
WORKDIR /srv
COPY pyproject.toml uv.lock ./
RUN python -m pip install --disable-pip-version-check --no-cache-dir uv==0.13.7 \
    && uv sync --locked --no-dev --no-install-project --no-cache

FROM python:3.13-slim
WORKDIR /srv
ENV PATH="/srv/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    EXCHANGE_DIR=/exchange
RUN install -d -m 0700 -o 10001 -g 10001 /exchange
COPY --from=dependencies /srv/.venv ./.venv
COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app
USER 10001:10001
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
