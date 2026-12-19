# syntax=docker/dockerfile:1.7
# Multi-stage lean CPU-first image for Xestal Global Alpha (Streamlit UI on :8501)
# Default build keeps image lean (~600-800 MB) without PyTorch/CUDA bloat.
# To bake in CPU-only PyTorch + multilingual HF sentiment, pass:
#   docker build --build-arg INSTALL_TORCH=true -t xestalnitish/xestal-global-alpha:ml .

FROM python:3.12-slim AS builder

ARG INSTALL_TORCH=false
ENV PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /build

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY requirements.txt ./
RUN pip install --upgrade pip && \
    pip install -r requirements.txt

RUN if [ "$INSTALL_TORCH" = "true" ]; then \
        pip install --index-url https://download.pytorch.org/whl/cpu "torch>=2.5.0" && \
        pip install "transformers>=4.46.0" "sentencepiece>=0.2.0" "protobuf>=5.28.0"; \
    fi

# ------------------------------------------------------------------------------
FROM python:3.12-slim AS runtime

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HF_HUB_DISABLE_XET=1 \
    PORT=8501 \
    HOME=/home/appuser

WORKDIR /app

# Create non-root user for safe writable cache/report mounts
RUN groupadd --gid 1000 appuser && \
    useradd --uid 1000 --gid 1000 --create-home --shell /bin/sh appuser

COPY --from=builder /opt/venv /opt/venv

# Copy application source & static assets only (never .env or local caches)
COPY --chown=appuser:appuser assets ./assets
COPY --chown=appuser:appuser .streamlit ./.streamlit
COPY --chown=appuser:appuser src ./src
COPY --chown=appuser:appuser app.py main.py README.md RESEARCH_NOTES.md pyproject.toml ./

RUN mkdir -p /app/data/runs /app/data/cache /app/reports/runs /home/appuser/.cache && \
    chown -R appuser:appuser /app/data /app/reports /home/appuser/.cache

USER appuser

EXPOSE 8501

HEALTHCHECK --interval=30s --timeout=10s --start-period=25s --retries=3 \
    CMD python -c "import os, urllib.request; port=os.environ.get('PORT','8501'); urllib.request.urlopen(f'http://127.0.0.1:{port}/_stcore/health', timeout=5).read()" || exit 1

CMD ["sh", "-c", "streamlit run app.py --server.address=0.0.0.0 --server.port=${PORT:-8501}"]
