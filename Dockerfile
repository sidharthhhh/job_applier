# syntax=docker/dockerfile:1.7
#
# Job Applier — production image
# Base: official Playwright image (Chromium + all system deps + Xvfb) pinned to the SAME
# version as requirements.txt, so browser binaries always match the Python package.
#
# Build:  docker build -t job-applier .
# Run:    docker compose run --rm app --naukri --profile sidharth --dry-run   (see compose.yaml)

ARG PLAYWRIGHT_VERSION=1.65.0

# ── Stage 1: build an isolated virtualenv with pinned deps ─────────────────────
FROM mcr.microsoft.com/playwright/python:v${PLAYWRIGHT_VERSION}-noble AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    VIRTUAL_ENV=/opt/venv

# The base image has no ensurepip (python3-venv), so create the venv without pip and
# install into it with the image's own pip (pip >= 22.3 supports --python).
COPY requirements.txt /tmp/requirements.txt
RUN python3 -m venv --without-pip "$VIRTUAL_ENV" \
 && pip --python "$VIRTUAL_ENV/bin/python" install -r /tmp/requirements.txt


# ── Stage 2: runtime ───────────────────────────────────────────────────────────
FROM mcr.microsoft.com/playwright/python:v${PLAYWRIGHT_VERSION}-noble AS runtime

ARG VERSION=dev
ARG REVISION=unknown
ARG CREATED=unknown

LABEL org.opencontainers.image.title="job-applier" \
      org.opencontainers.image.description="AI job application automator: LinkedIn, Wellfound, Naukri, Remote Radar" \
      org.opencontainers.image.source="https://github.com/sidharthhhh/job_applier" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.created="${CREATED}" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.authors="Sidharth Shukla" \
      org.opencontainers.image.vendor="Sidharth Shukla"

ENV VIRTUAL_ENV=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    # Browsers ship with the base image
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    # Never wait for manual logins / keyboard input inside the container
    NON_INTERACTIVE=true \
    USE_XVFB=true \
    TZ=Asia/Kolkata \
    # Runtime state lives on mounted volumes, never in the image
    LINKEDIN_CHROME_PROFILE_DIR=/data/chrome-profiles \
    WELLFOUND_SESSION_DIR=/data/sessions/wellfound \
    NAUKRI_SESSION_DIR=/data/sessions/naukri

COPY --from=builder /opt/venv /opt/venv

WORKDIR /app

# Application code only (.dockerignore keeps secrets, profiles, resumes and sessions out)
COPY --chown=pwuser:pwuser . /app
COPY --chown=pwuser:pwuser docker/entrypoint.sh /usr/local/bin/entrypoint.sh

# Normalise line endings (Windows checkouts) and prepare writable mount points for the non-root user
RUN sed -i 's/\r$//' /usr/local/bin/entrypoint.sh \
 && chmod 0755 /usr/local/bin/entrypoint.sh \
 && mkdir -p /app/session /app/exports /app/profiles /app/assets \
             /data/chrome-profiles /data/sessions/wellfound /data/sessions/naukri \
 && chown -R pwuser:pwuser /app/session /app/exports /data \
 && python -m compileall -q /app

# Least privilege: the Playwright image ships an unprivileged 'pwuser' (uid 1001)
USER pwuser

# Batch CLI (not a server): no ports, no healthcheck. Exit code reflects run success.
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["--help"]
