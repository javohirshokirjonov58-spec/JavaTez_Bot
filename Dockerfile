FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Run as non-root user for process isolation
RUN groupadd --system javatez && useradd --system --gid javatez --create-home javatez

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY migrations ./migrations
COPY alembic.ini pyproject.toml ./

RUN mkdir -p /app/storage /app/logs && chown -R javatez:javatez /app

USER javatez

CMD ["python", "-m", "app.main"]
