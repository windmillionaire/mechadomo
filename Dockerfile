# Cloud Run container image for the optional Personal Toolbox Wake Portal (`portal/`).
# Note: This builds ONLY the Wake Portal web service (used by `gcloud run deploy --source .`).
# For the local Docker AI agent sandbox image, see `docker/agent.Dockerfile`.
FROM python:3.12-slim

WORKDIR /app

COPY portal/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY packages/toolbox-core ./packages/toolbox-core
RUN pip install --no-cache-dir ./packages/toolbox-core

COPY catalog.json catalog.local.json* ./
COPY portal ./portal

RUN useradd --system --create-home --home-dir /home/appuser --shell /usr/sbin/nologin appuser \
  && chown -R appuser:appuser /app

USER appuser

ENV PYTHONUNBUFFERED=1
EXPOSE 8080

CMD ["uvicorn", "portal.main:app", "--host", "0.0.0.0", "--port", "8080"]
