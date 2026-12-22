ARG PYTHON=python:3.14-slim-trixie@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76

FROM ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv

FROM ${PYTHON} AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/app
WORKDIR /src
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-cache --no-dev --no-install-project
COPY README.md LICENSE ./
COPY src ./src
RUN uv sync --locked --no-cache --no-dev --no-editable

FROM ${PYTHON}
LABEL org.opencontainers.image.title="seerr-scout" \
      org.opencontainers.image.description="MCP server that finds and requests films and series through Seerr" \
      org.opencontainers.image.source="https://github.com/26zl/seerr-scout" \
      org.opencontainers.image.licenses="MIT"
# The server installs nothing, and pip carries older packages of its own.
RUN pip uninstall --yes --quiet --root-user-action ignore pip
COPY --from=build /app /app
ENV PATH="/app/bin:$PATH" PYTHONUNBUFFERED=1 SCOUT_HOST=0.0.0.0
USER 65532:65532
EXPOSE 5056
HEALTHCHECK --interval=60s --timeout=10s --start-period=20s CMD ["seerr-scout", "--healthcheck"]
ENTRYPOINT ["seerr-scout"]
CMD ["--http"]
