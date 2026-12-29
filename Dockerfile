# Stateside Time: the page and the time, served from this machine's clock.
# chrony stays on the host; see SETUP.md for how its status reaches the container.
# Pinned to an exact image; Dependabot proposes updates.
FROM python:3.13-alpine@sha256:2dafa4c95926379dcc636436837cce19e084c7c42cf65f141e011529febca06e

LABEL org.opencontainers.image.title="Stateside Time" \
      org.opencontainers.image.source="https://github.com/mullaneywt/stateside-time" \
      org.opencontainers.image.licenses="MIT"
# The release workflow adds the version and the commit to these labels.

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
# The licences travel with every copy, as they ask
COPY server.py index.html LICENSE THIRD-PARTY.txt ./

# The one folder the server writes to, and only with HIDE_POSITION=yes. compose.yaml keeps it
# in a volume, which takes its owner from here.
RUN mkdir -m 700 /state && chown 10001:10001 /state

# No named user is needed: port 8080 needs no privilege.
USER 10001:10001
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/time', timeout=3)"]

ENTRYPOINT ["python", "server.py", "--bind", "0.0.0.0", "--port", "8080", "--status-file", "/status/tracking", "--state-dir", "/state"]
# Extra options go after the image name, or in `command:` in compose.yaml.
