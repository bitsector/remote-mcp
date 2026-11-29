FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install . && useradd --uid 10001 --no-create-home app

USER app
# Listen on all interfaces inside the container. Cloud Run sets PORT itself.
ENV HOST=0.0.0.0 \
    PORT=8080
EXPOSE 8080
CMD ["remote-mcp"]
