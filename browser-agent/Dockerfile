# 只读浏览器智能体镜像：非 root、只读优先、Chromium 受资源限制
# 构建：docker build -t browser-agent:0.1 .
# 运行（stdio MCP）：docker run --rm -i --memory=768m --cpus=1 browser-agent:0.1
FROM mcr.microsoft.com/playwright/python:v1.49.0-noble

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
COPY scripts ./scripts

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir ".[browser]" \
    && useradd --create-home --shell /usr/sbin/nologin agent \
    && mkdir -p /data/evidence /tmp/ba \
    && chown -R agent:agent /app /data /tmp/ba

USER agent
# 只暴露 MCP stdio 入口；如需 HTTP 调度再挂 FastAPI 入口（见 README）
ENTRYPOINT ["python", "-m", "browser_agent.mcp_server"]
