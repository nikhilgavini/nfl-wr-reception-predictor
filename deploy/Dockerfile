# The pipeline image. Build it from the repository root:
#   docker build -f deploy/Dockerfile -t wr-props .
# 3.12 because the saved model came from it: uv.lock picks another scikit-learn on 3.11.
FROM python:3.12-slim-bookworm AS build
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /bin/
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
# Dependencies first, so that a code change does not install them again.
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
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    WR_PROPS_DATA_DIR=/srv/wr-props/data \
    WR_PROPS_MODEL_DIR=/srv/wr-props/models
USER app
WORKDIR /srv/wr-props
ENTRYPOINT ["wr-props"]
CMD ["--help"]
