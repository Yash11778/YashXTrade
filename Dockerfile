# ---------------------------------------------------------------------------
# YashXTrade — Backend image (for Render)
#
# LightGBM needs the OpenMP runtime (libgomp1), which slim images don't ship.
# ---------------------------------------------------------------------------
FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Install Python deps first (better layer caching)
COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

# Copy the rest of the application (code, data_daily/, quant_models/)
COPY . .

# Render provides $PORT at runtime
ENV PORT=8000
EXPOSE 8000

# Single worker: the live engine keeps market state and the model in memory.
CMD gunicorn api.app:app \
    --worker-class uvicorn.workers.UvicornWorker \
    --workers 1 \
    --bind 0.0.0.0:${PORT} \
    --timeout 120
