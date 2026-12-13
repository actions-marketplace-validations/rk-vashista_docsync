FROM python:3.12-slim

LABEL org.opencontainers.image.title="docsync" \
      org.opencontainers.image.description="Self-healing technical documentation"

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/docsync
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir ".[embeddings]"

# GitHub mounts the checked-out repository at /github/workspace and sets it as the cwd.
ENTRYPOINT ["docsync", "action"]
