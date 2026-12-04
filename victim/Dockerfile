# One image for all three demo services; SERVICE_NAME picks the role at deploy time.
# Build both variants once:
#   docker build -t $REPO/victim:good   --build-arg BUILD_VARIANT=good   victim/
#   docker build -t $REPO/victim:broken --build-arg BUILD_VARIANT=broken victim/
# (or: gcloud builds submit victim/ --config victim/cloudbuild.yaml)
FROM python:3.12-slim

ARG BUILD_VARIANT=good
ENV BUILD_VARIANT=${BUILD_VARIANT} \
    PYTHONUNBUFFERED=1 \
    PORT=8080

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py .

CMD exec uvicorn app:app --host 0.0.0.0 --port ${PORT} --no-access-log
