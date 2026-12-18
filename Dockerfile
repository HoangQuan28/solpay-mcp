# solpay-mcp container image
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Install only the project metadata and source; no external runtime dependencies.
COPY pyproject.toml README.md LICENSE ./
COPY solpay_mcp ./solpay_mcp

RUN useradd --create-home --shell /usr/sbin/nologin --uid 10001 app \
    && mkdir -p /home/app/.cache/solpay-mcp \
    && chown -R app:app /app /home/app/.cache

USER app

EXPOSE 8790

CMD ["python3", "-m", "solpay_mcp.cli", "serve", "--host", "0.0.0.0", "--port", "8790"]
