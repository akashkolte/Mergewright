# The agent: Mergewright itself, with the Docker command line it needs to start sandboxes.
# Used through compose.yaml (build context: the repository root). It holds no secret.
FROM docker:29.2.0-cli@sha256:ae2609c051339b48c157d97edc4f1171026251607b29a2b0f25f990898586334 AS docker-cli

# The same base as the sandbox image (docker/python/Dockerfile).
FROM python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/* \
    && git config --system --add safe.directory '*'
# Not Debian's docker.io package: it is version 20.10, which current Docker servers refuse.
COPY --from=docker-cli /usr/local/bin/docker /usr/local/bin/docker
WORKDIR /opt/mergewright
COPY pyproject.toml README.md ./
COPY src src
RUN pip install --no-cache-dir -e ".[dev]"
USER 1000:1000
# TMPDIR (set in compose.yaml) must exist, or Python silently uses /tmp.
ENTRYPOINT ["sh", "-c", "mkdir -p \"${TMPDIR:-/tmp}\" && exec \"$@\"", "--"]
CMD ["mergewright", "--help"]
