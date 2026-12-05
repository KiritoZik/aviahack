FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.lock ./
RUN pip install --no-cache-dir --require-hashes -r requirements.lock \
    && useradd --system --uid 10001 --no-create-home arcticflow \
    && mkdir -p /var/lib/arcticflow/pilot \
    && touch /var/lib/arcticflow/pilot/.keep \
    && chown -R arcticflow /var/lib/arcticflow/pilot \
    && chmod 700 /var/lib/arcticflow/pilot

COPY alembic.ini ./
COPY alembic ./alembic
COPY arcticflow ./arcticflow
COPY --from=models contracts/*.py ./contracts/
COPY --from=models forecast ./forecast
COPY --from=models logistics ./logistics
USER arcticflow

CMD ["sh", "-ec", "python -m arcticflow.monitoring.pilot_credentials && exec uvicorn arcticflow.api.main:app --host 0.0.0.0 --port 8000"]
