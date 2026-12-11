FROM python:3.13-alpine

LABEL org.opencontainers.image.source="https://github.com/Tommes4711/minecraft-restore-ui" \
      org.opencontainers.image.description="Web UI to restore itzg/mc-backup archives of a Minecraft server" \
      org.opencontainers.image.licenses="MIT"

# docker-cli: stops/starts the Minecraft containers through the Docker socket
# tar:        GNU tar, to check and extract the archives
# tzdata:     so the times shown in the UI follow the TZ setting
RUN apk add --no-cache docker-cli tar tzdata \
 && pip install --no-cache-dir flask gunicorn

WORKDIR /app
COPY app.py /app/app.py
COPY static /app/static

# Version shown in the footer; set by the GitHub workflow
ARG BUILD_SHA=
ARG BUILD_DATE=
ENV BUILD_SHA=$BUILD_SHA BUILD_DATE=$BUILD_DATE

EXPOSE 8080

# Exactly one worker: the state of the running job is kept in memory.
CMD ["gunicorn", "-b", "0.0.0.0:8080", "-w", "1", "--threads", "4", "app:app"]
