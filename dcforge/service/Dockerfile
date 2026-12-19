# dcforge service image (DEPLOY-CONTRACT.md section 4). Build from dcforge/:
#   docker build -f service/Dockerfile -t dcforge-service .
# The image holds code only. The catalogue comes from DCFORGE_CATALOGUE at run time (a path or an https URL, e.g. a
# dcforge-data release asset or your own copy of it); secrets come from the runtime environment, never the image.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git gh ca-certificates \
    && rm -rf /var/lib/apt/lists/* && useradd -m -u 10001 dcforge
WORKDIR /app
COPY service/requirements.txt service/requirements.txt
RUN pip install --no-cache-dir -r service/requirements.txt
COPY tools/refarch tools/refarch
COPY equipment/tools/schema.py equipment/tools/schema.py
COPY service/refarch_service service/refarch_service
ENV DCFORGE_MODE=prod DCFORGE_CACHE_DIR=/tmp/dcforge PYTHONUNBUFFERED=1
USER dcforge
EXPOSE 8790
HEALTHCHECK CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8790/api/health')"
CMD ["uvicorn", "refarch_service.app:app", "--app-dir", "/app/service", "--host", "0.0.0.0", "--port", "8790", "--proxy-headers"]
