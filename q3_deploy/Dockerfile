# API image. The compose build context is the repository root, so every
# COPY path starts there (see docker-compose.yml).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /srv
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY q1_api ./q1_api

# The database and exports live on the api_data volume; create the mount
# points so the container also works with an empty volume.
RUN mkdir -p /data /data/exports

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--app-dir", "q1_api", "--host", "0.0.0.0", "--port", "8000"]
