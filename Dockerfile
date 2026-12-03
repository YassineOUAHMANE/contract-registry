# --- build stage: resolve and install into an isolated virtualenv -----------------------
FROM python:3.12-slim AS builder

ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH

WORKDIR /build
# Dependencies first, in their own layer: a code change does not reinstall them.
# An empty package stands in for src/ so that pip can resolve the project's dependencies.
COPY pyproject.toml README.md LICENSE constraints.txt ./
RUN mkdir -p src/contract_registry && touch src/contract_registry/__init__.py \
    && pip install --upgrade pip && pip install -c constraints.txt . \
    && rm -rf src build

COPY src ./src
RUN pip install --no-deps --force-reinstall .

# --- runtime stage: no compilers, no source tree, non-root ------------------------------
FROM python:3.12-slim

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin app
COPY --from=builder /opt/venv /opt/venv

USER app
WORKDIR /home/app
EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=3s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz')"

CMD ["uvicorn", "contract_registry.api.app:create_app", "--factory", \
     "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--no-access-log"]
