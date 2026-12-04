# Build from the repo root:  docker build -f commander/Dockerfile -t commander .
# victim/infra.py's GcpPlatform drives Cloud Run through the gcloud CLI, so the
# image includes it. The service account it runs as (commander-sa) is what limits
# what gcloud can change: run.developer on the three pp-* services only.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN apt-get update && apt-get install -y --no-install-recommends curl gnupg ca-certificates \
 && curl -fsSL https://packages.cloud.google.com/apt/doc/apt-key.gpg | gpg --dearmor -o /usr/share/keyrings/cloud.google.gpg \
 && echo "deb [signed-by=/usr/share/keyrings/cloud.google.gpg] https://packages.cloud.google.com/apt cloud-sdk main" \
    > /etc/apt/sources.list.d/google-cloud-sdk.list \
 && apt-get update && apt-get install -y --no-install-recommends google-cloud-cli \
 && rm -rf /var/lib/apt/lists/*
RUN useradd --create-home --uid 10001 app
WORKDIR /app
COPY commander/requirements.txt /app/commander/requirements.txt
RUN pip install --no-cache-dir -r commander/requirements.txt
COPY shared /app/shared
COPY victim /app/victim
COPY investigator/__init__.py investigator/a2a_client.py investigator/llm.py /app/investigator/
COPY commander /app/commander
USER app
ENV PORT=8080 PAGERPILOT_PLATFORM=gcp
CMD ["sh", "-c", "uvicorn commander.main:app --host 0.0.0.0 --port ${PORT}"]
