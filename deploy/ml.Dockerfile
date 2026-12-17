FROM python:3.12-slim-bookworm
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 MPLCONFIGDIR=/tmp/matplotlib
RUN apt-get update --error-on=any \
    && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 10001 --create-home --shell /usr/sbin/nologin inference
COPY requirements-lock.txt deploy/requirements-inference.txt ./
RUN python -m pip install --no-cache-dir --only-binary=:all: -c requirements-lock.txt -r requirements-inference.txt \
    && python -m pip check
COPY ml/ ./ml/
COPY ml-api/app/ ./ml-api/app/
COPY docs/dataset_analytics.json docs/model_comparison_report.json ./docs/
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=90s --retries=4 \
  CMD ["python","-c","from urllib.request import urlopen; import json,sys; sys.exit(json.load(urlopen('http://127.0.0.1:8000/ready',timeout=3))['status']!='ready')"]
CMD ["python","-m","uvicorn","app.main:app","--app-dir","ml-api","--host","0.0.0.0","--port","8000","--workers","1","--timeout-graceful-shutdown","60"]
