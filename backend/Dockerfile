FROM python:3.12-slim

ARG WITH_NSFW_CLASSIFIER=false
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    RPC_DATA_DIR=/data RPC_SCENARIOS_DIR=/app/scenarios RPC_WORKFLOWS_DIR=/app/workflows

WORKDIR /app
COPY requirements.txt requirements-nsfw.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
 && if [ "$WITH_NSFW_CLASSIFIER" = "true" ]; then pip install --no-cache-dir -r requirements-nsfw.txt; fi
COPY app ./app

RUN useradd --create-home --uid 1000 app && mkdir -p /data && chown app /data
USER app
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
