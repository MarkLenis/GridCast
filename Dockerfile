# One image for every role: daily jobs, Azure ML steps and the API.
# The served model is baked in: put it in models/serving/ before the build
# (optional; without it the API answers through its fallback chain and is not ready).
FROM python:3.12-slim-bookworm AS build
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY README.md ./
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

FROM python:3.12-slim-bookworm
# LightGBM needs the OpenMP runtime.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 10001 --no-create-home gridcast
COPY --from=build /app/.venv /app/.venv
COPY model[s]/serving/ /app/model/
ARG MODEL_VERSION=""
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 \
    GRIDCAST_MODEL_DIR=/app/model GRIDCAST_MODEL_VERSION=${MODEL_VERSION}
USER 10001
EXPOSE 8000
ENTRYPOINT ["gridcast"]
CMD ["--help"]
