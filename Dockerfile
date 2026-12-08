FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 MCP_TRANSPORT=http
COPY pyproject.toml README.md ./
COPY src/ src/
RUN pip install --no-cache-dir ".[remote]"
# No config or secrets baked in: mount config.yaml (e.g. from Secret Manager) and
# set FUNNEL_CONFIG; tokens come from the platform as environment variables.
CMD ["hubspot-funnel-mcp"]
