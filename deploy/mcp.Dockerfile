FROM python:3.12-slim-trixie

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN apt-get update --error-on=any \
    && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*
COPY mcp_demo/requirements.txt ./requirements.txt
RUN python -m pip install --no-cache-dir --only-binary=:all: --requirement requirements.txt \
    && python -m pip check
COPY mcp_demo/*.py ./mcp_demo/
USER 10001:10001
HEALTHCHECK --interval=20s --timeout=4s --start-period=15s --retries=3 CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8010/health', timeout=2).close()"]
CMD ["python", "-m", "uvicorn", "mcp_demo.server:app", "--host", "127.0.0.1", "--port", "8010", "--limit-concurrency", "24"]
