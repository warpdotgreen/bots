# warp.green notifications bot.
#   - Polls the watcher API every 60 s and posts new bridge messages to the Telegram channel.
#   - Admin chats get a START/STOP menu that publishes pre-signed Nostr control notes
#     with `cli.py control publish-signed-{start,stop}`.
#
# main.py runs the CLI from a sibling `cli` folder (../cli) with cli/venv/bin/python, so this
# builds on the CLI image (/app) pinned by digest, like warpdotgreen/watcher.
ARG CLI_IMAGE=ghcr.io/warpdotgreen/cli@sha256:12663bf4b6d10c1321100842e3b4049c1779341ecbbcf326626f24eb04684c1e
FROM ${CLI_IMAGE}

RUN pip install --no-cache-dir \
      python-telegram-bot==21.9 \
      python-dotenv==1.0.1 \
      requests==2.32.3

COPY main.py /srv/notifications/main.py
# The CLI image installs its packages into the system Python, not /app/venv, so replace the
# venv python main.py calls with a wrapper for the system interpreter (a symlink would still
# pick up the venv's empty site-packages through pyvenv.cfg).
RUN ln -s /app /srv/cli \
 && rm /app/venv/bin/python \
 && printf '#!/bin/sh\nexec %s "$@"\n' "$(command -v python)" > /app/venv/bin/python \
 && chmod 755 /app/venv/bin/python \
 && useradd --uid 10001 --create-home warp \
 && mkdir -p /data/signed && chown -R warp:warp /data

# notifications.txt (ids already posted) is written to the working directory: mount a
# volume at /data and seed it before the first start, or the bot reposts the whole history.
WORKDIR /data
USER 10001
ENV SIGNED_DIR=/data/signed \
    PYTHONUNBUFFERED=1

ENTRYPOINT ["python", "/srv/notifications/main.py"]
