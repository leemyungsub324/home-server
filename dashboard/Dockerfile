FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY api/requirements.txt ./
RUN pip install -r requirements.txt
COPY api/server.py ./
COPY web ./web

# docker build --target test dashboard
FROM base AS test
RUN pip install pytest
COPY tests ./tests
RUN PYTHONPATH=/app python -m pytest tests -q -p no:cacheprovider

FROM base AS runtime
USER 1000:1000
CMD ["python", "server.py"]
