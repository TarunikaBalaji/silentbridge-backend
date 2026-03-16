# SilentBridge Backend — Dockerfile
# Deployed to Google Cloud Run

FROM python:3.11-slim

# Set working directory
WORKDIR /app

# Install dependencies first (layer caching)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy backend source
COPY . .

# Copy frontend into static/ so Cloud Run serves the full app
# (frontend/index.html → backend/static/index.html)
# This happens in deploy.sh before docker build

EXPOSE 8080

ENV ENVIRONMENT=production
ENV PORT=8080

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8080", "--workers", "1"]
