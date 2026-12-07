# Training image for Azure ML: the package image plus the locked `azureml` group
# (MLflow and its Azure ML plugin), kept out of the serving image.
#   docker build -t gridcast .
#   docker build -f azureml/Dockerfile --build-arg BASE_IMAGE=gridcast -t gridcast-train .
ARG BASE_IMAGE=gridcast
FROM ${BASE_IMAGE}
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0
# Azure ML runs the command as root and mounts inputs and outputs itself.
USER root
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --group azureml --no-install-project --inexact --no-cache \
    && rm pyproject.toml uv.lock
ENTRYPOINT []
CMD ["gridcast", "--help"]
