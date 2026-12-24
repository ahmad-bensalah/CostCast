FROM python:3.12-slim

# lightgbm needs OpenMP
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir uv==0.11.18

ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PATH=/opt/venv/bin:$PATH
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
COPY dbt ./dbt
COPY config.toml config.ci.toml ./
RUN uv sync --frozen --no-dev && useradd -m -u 1000 costcast && mkdir -p data reports \
    && chown -R costcast /app
USER costcast
EXPOSE 8000
CMD ["costcast", "serve"]
