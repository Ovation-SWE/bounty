# The Bounty server for a home server (NAS). Build from the repository root:
#   docker build -f deploy/Dockerfile -t bounty .
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /app
COPY server/pyproject.toml server/uv.lock server/README.md server/.python-version ./
RUN uv sync --frozen --no-dev --no-install-project
COPY server/src ./src
RUN uv sync --frozen --no-dev
ARG GIT_SHA=dev
ENV GIT_SHA=$GIT_SHA BOUNTY_DATA=/data PATH="/app/.venv/bin:$PATH"
VOLUME /data
EXPOSE 8777 8778
HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8777/api/hello')"
CMD ["bounty", "serve", "--host", "0.0.0.0", "--port", "8777", "--calendar-port", "8778"]
