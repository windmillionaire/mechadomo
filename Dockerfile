FROM python:3.12-slim

WORKDIR /app

COPY portal/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY packages/toolbox-core ./packages/toolbox-core
RUN pip install --no-cache-dir --no-deps ./packages/toolbox-core

COPY catalog.json catalog.local.json* ./
COPY portal ./portal

ENV PYTHONUNBUFFERED=1
EXPOSE 8080

CMD ["uvicorn", "portal.main:app", "--host", "0.0.0.0", "--port", "8080"]
