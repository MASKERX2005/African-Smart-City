# CityBin Copilot - small, non-root image
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 CITYBIN_DATA_DIR=/data
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY citybin ./citybin
COPY manage.py ./
COPY tools ./tools
RUN useradd --system --uid 10001 --no-create-home citybin && mkdir /data && chown citybin /data
USER citybin
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz',timeout=2).status==200 else 1)"
# one worker with threads: the escalation thread and the in-memory rate limiter live in the process
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "1", "--threads", "8", "--access-logfile", "-", "citybin:create_app()"]
