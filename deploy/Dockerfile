# The whole app: API, pages and pipeline. deploy/release.sh builds it on the Jetson. By hand,
# from the repository root:
#   docker build -f deploy/Dockerfile -t wr-props .
FROM node:24-bookworm-slim AS web
WORKDIR /web
# Dependencies first, here and below, so that a code change does not install them again.
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web ./
RUN npm run build

# 3.12 because the saved model came from it: uv.lock picks another scikit-learn on 3.11.
FROM python:3.12-slim-bookworm AS build
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /bin/
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY README.md ./
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

FROM python:3.12-slim-bookworm
# The same user ID as the Jetson's owner, so files in the mounted folders stay theirs.
RUN useradd --uid 1000 --create-home app \
    && install -d -o app -g app /srv/wr-props/data /srv/wr-props/models
COPY --from=build /app/.venv /app/.venv
COPY --from=web /web/dist /app/web
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    WR_PROPS_DATA_DIR=/srv/wr-props/data \
    WR_PROPS_MODEL_DIR=/srv/wr-props/models \
    WR_PROPS_WEB_DIR=/app/web
USER app
WORKDIR /srv/wr-props
ENTRYPOINT ["wr-props"]
CMD ["--help"]
