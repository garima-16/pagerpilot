# Investigator A2A server. Build from the repo root:
#   docker build -f investigator/Dockerfile -t investigator .
# (or: gcloud builds submit --config investigator/cloudbuild.yaml)
#
# The search index is not baked in (it needs the NVIDIA key to embed the
# corpus): the server builds it once at startup from investigator/corpus.
# Secrets arrive as env vars from Secret Manager: NVIDIA_API_KEY, INVESTIGATOR_TOKEN.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN useradd --create-home --uid 10001 app
WORKDIR /app
COPY investigator/requirements.txt /app/investigator/requirements.txt
RUN pip install --no-cache-dir -r investigator/requirements.txt
COPY shared /app/shared
COPY investigator /app/investigator
RUN mkdir -p /app/investigator/index && chown -R app /app/investigator/index
USER app
ENV PORT=8080 PAGERPILOT_PLATFORM=gcp
CMD ["sh", "-c", "python -m investigator.a2a_server --host 0.0.0.0 --port ${PORT}"]
