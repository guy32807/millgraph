# One image for all the Python services. The command decides which one runs.
FROM python:3.13-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.14 /uv /bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
# The libraries change less often than our code, so Docker can keep this layer.
COPY services/pyproject.toml services/uv.lock ./
RUN uv sync --locked --no-dev

FROM python:3.13-slim
RUN useradd --uid 10001 --no-create-home millgraph
WORKDIR /app
COPY --from=build /app/.venv .venv
COPY services/millgraph millgraph
COPY data data
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 MILLGRAPH_DATA=/app/data
USER 10001
CMD ["uvicorn", "millgraph.api:app", "--host", "0.0.0.0", "--port", "9300", "--no-access-log"]
