# SourceVerifier Docker Image
# Multi-stage build for a self-contained application with bundled frontend
#
# Build: docker build -t refchecker .
# Run:   docker run -p 127.0.0.1:8000:8000 refchecker

# =============================================================================
# Stage 1: Build the frontend
# =============================================================================
FROM node:20-slim AS node-builder

WORKDIR /build

# Copy package files first for better layer caching
COPY web-ui/package*.json ./

# Install dependencies
RUN IBM_TELEMETRY_DISABLED=true npm ci --no-audit --no-fund

# Copy source and build
COPY web-ui/ ./
RUN npm run build

# =============================================================================
# Stage 2: Build Python dependencies
# =============================================================================
FROM python:3.11-slim AS python-builder

WORKDIR /build

# Install build dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libffi-dev \
    && rm -rf /var/lib/apt/lists/*

# Create virtual environment
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Install Python dependencies (lightweight, no GPU libs)
COPY requirements-docker.txt .
RUN pip install --no-cache-dir --upgrade pip wheel && \
    pip install --no-cache-dir -r requirements-docker.txt

# ReportLab's unused DarkGarden example font is GPL-licensed.
RUN find /opt/venv -path '*/reportlab/fonts/DarkGarden*' -type f -delete

# =============================================================================
# Stage 3: Runtime image
# =============================================================================
FROM python:3.11-slim AS runtime

LABEL org.opencontainers.image.title="SourceVerifier"
LABEL org.opencontainers.image.description="Academic paper reference validation tool"
LABEL org.opencontainers.image.source="https://github.com/katalyst-education/refChecker_sourceVer"
LABEL org.opencontainers.image.licenses="MIT"

# Install runtime dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    # Fonts for thumbnail generation
    fonts-dejavu-core \
    # Health check
    curl \
    # The acl-anthology library fetches the Anthology's metadata with git
    git \
    && rm -rf /var/lib/apt/lists/* \
    && apt-get clean

# Create non-root user
RUN groupadd --gid 1000 refchecker && \
    useradd --uid 1000 --gid refchecker --shell /bin/bash --create-home refchecker

# Set working directory
WORKDIR /app

# Copy virtual environment from builder
COPY --from=python-builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Copy application source
COPY --chown=refchecker:refchecker src/ ./src/
COPY --chown=refchecker:refchecker backend/ ./backend/
COPY --chown=refchecker:refchecker scripts/ ./scripts/
COPY --chown=refchecker:refchecker pyproject.toml ./
COPY --chown=refchecker:refchecker LICENSE THIRD_PARTY_NOTICES.md ./

# Copy bundled frontend from node builder
COPY --from=node-builder --chown=refchecker:refchecker /build/dist ./backend/static/

# Create data directory for persistent storage
RUN mkdir -p /app/data && chown refchecker:refchecker /app/data

# Environment variables
ENV PYTHONPATH="/app/src:/app" \
    PYTHONUNBUFFERED=1 \
    REFCHECKER_DATA_DIR="/app/data" \
    UVICORN_LIMIT_MAX_REQUESTS=5000

# Commit the image was built from; recorded in debug run metadata (meta.json).
# Declared late so a new commit only invalidates this cheap layer.
ARG REFCHECKER_GIT_SHA=unknown
LABEL org.opencontainers.image.revision=${REFCHECKER_GIT_SHA}
ENV REFCHECKER_GIT_SHA=${REFCHECKER_GIT_SHA}

# Switch to non-root user
USER refchecker

# Expose port
EXPOSE 8000

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD curl --noproxy "*" -fsS "http://127.0.0.1:${PORT:-8000}/api/health" || exit 1

# Default command — reads PORT env var at runtime (Render, Railway, etc.)
# Falls back to 8000 if PORT is not set
ENTRYPOINT ["python", "-m", "backend"]
CMD ["--host", "0.0.0.0"]
