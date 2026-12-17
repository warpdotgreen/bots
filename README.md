# warp.green bots

Long-running helper bots for the warp.green bridge, moved from yakuhito's server.

| Folder | What it does |
|---|---|
| [`notifications/`](notifications/) | Telegram bot: posts every bridge message to the warp.green channel, and gives admins a START/STOP menu for pre-signed Nostr control notes. |

## notifications

**Channel posts.** Every 60 seconds the bot reads the watcher API (`WATCHER_URL`) and posts each new
message (`source destination nonce status`) to `TELEGRAM_CHANNEL_ID`. Ids it has already posted are
kept in `notifications.txt` in the working directory.

> **Seed `notifications.txt` before the first start.** Without it the bot treats the whole history as
> new and reposts every message to the channel. Copy the current file from the server that runs the
> bot today, at the moment that bot is stopped.

**START/STOP menu.** Chats listed in `TELEGRAM_ADMIN_CHAT_IDS` can message the bot and get a menu of
the pending pre-signed notes in `SIGNED_DIR` (`stop_<id>.json`, `start_<id>.json`). Pressing one runs
`cli.py control publish-signed-stop|start <file>` and renames the file once a relay accepts it.

- Make the notes with `cli.py control sign-stop <id>` / `sign-start <id>` (prints the signed event
  JSON). They must be signed by keys in the validators' `nostr.control_stop_authors` /
  `control_start_authors`.
- The CLI reads the relay list and control authors from `config.json` in its own folder
  (`/app/config.json` in the image): mount the validators' current config there.

### Configuration

| Variable | Meaning |
|---|---|
| `TELEGRAM_BOT_TOKEN` | Bot token from @BotFather (secret). |
| `TELEGRAM_CHANNEL_ID` | Numeric id of the channel the bot posts to. |
| `TELEGRAM_ADMIN_CHAT_IDS` | Comma-separated chat ids allowed to use the START/STOP menu. |
| `WATCHER_URL` | Watcher API endpoint returning the latest messages. |
| `SIGNED_DIR` | Writable folder of pre-signed notes (image default `/data/signed`). |

See [`notifications/.env.example`](notifications/.env.example).

### Running

```sh
docker build -t warp-notifications notifications
docker run --env-file notifications/.env \
  -v "$PWD/data:/data" \
  -v "$PWD/config.json:/app/config.json:ro" \
  warp-notifications
```

Run exactly one instance: two would post every message twice.
