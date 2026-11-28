# Traffic Intelligence Backend - container image
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Install dependencies first for better layer caching.
# swagger-ui-bundle is included so /docs serves its Swagger UI assets locally
# instead of from a CDN (required for air-gapped clusters).
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code.
COPY src ./src
COPY tests ./tests

# Run as a non-root user.
RUN useradd -m -u 10001 appuser && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

# Kubernetes sends SIGTERM; uvicorn + pipeline handle graceful shutdown.
CMD ["python", "-m", "src.main"]
