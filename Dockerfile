# Stateside Time: the page and the time, served from this machine's clock.
# chrony stays on the host; see SETUP.md for how its status reaches the container.
# Pinned to an exact image; Dependabot proposes updates.
FROM python:3.13-alpine@sha256:2dafa4c95926379dcc636436837cce19e084c7c42cf65f141e011529febca06e

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY server.py index.html ./

# No named user is needed: nothing is written, and port 8080 needs no privilege.
USER 10001:10001
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/time', timeout=3)"]

ENTRYPOINT ["python", "server.py", "--bind", "0.0.0.0", "--port", "8080", "--status-file", "/status/tracking"]
# Extra options go after the image name, or in `command:` in compose.yaml.
