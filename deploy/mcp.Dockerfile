FROM python:3.12.10-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY mcp_demo/requirements.txt ./requirements.txt
RUN python -m pip install --no-cache-dir --requirement requirements.txt
COPY mcp_demo/*.py ./mcp_demo/
USER 10001:10001
CMD ["python", "-m", "uvicorn", "mcp_demo.server:app", "--host", "127.0.0.1", "--port", "8010", "--limit-concurrency", "24"]
