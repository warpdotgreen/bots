import asyncio
import contextlib
import os
import traceback

import requests
from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CallbackQueryHandler, MessageHandler, filters

load_dotenv()

WATCHER_URL = os.getenv('WATCHER_URL')
TELEGRAM_BOT_TOKEN = os.getenv('TELEGRAM_BOT_TOKEN')
CHANNEL_ID = os.getenv('TELEGRAM_CHANNEL_ID')

APP_DIR = os.path.dirname(os.path.abspath(__file__))
CLI_DIR = os.path.abspath(os.path.join(APP_DIR, '..', 'cli'))
SIGNED_DIR = os.getenv('SIGNED_DIR') or os.path.join(APP_DIR, 'signed')

PUBLISH_TIMEOUT_SECONDS = 60
CALLBACK_LIMIT = 64
EMPTY_MENU_TEXT = 'No pending signed events.'
MENU_CAPTION = 'Pending signed events'
CALLBACK_REFRESH = 'r'

# One publish at a time: existence check, subprocess, rename, and the follow-up menu.
publish_lock = asyncio.Lock()
_notify_task = None


def load_admin_chat_ids():
    raw = os.getenv('TELEGRAM_ADMIN_CHAT_IDS', '')
    ids = set()
    for part in raw.split(','):
        part = part.strip()
        if part:
            ids.add(int(part))
    return ids


ADMIN_CHAT_IDS = load_admin_chat_ids()


def fetch_data():
    response = requests.get(WATCHER_URL)
    return response.json()

def format_message(data):
    source_chain = data['source_chain']
    destination_chain = data['destination_chain']
    nonce = data['nonce']
    status = data['status']

    send_msg = True
    message = f"Message 0x{nonce[:2]}\\.\\.\\.{nonce[-4:]} \\(`{source_chain}` \\-\\> `{destination_chain}`\\) was **{status}**\\."
    if 'parsed' in data and data['parsed'].get('token_symbol', False):
        token = data['parsed']['token_symbol']
        amount = int(data['parsed']['amount_mojo'])
        if token == 'XCH':
            amount /= 10**12
        else:
            amount /= 1000
        amount = str(amount).replace('.', '\\.')
        message += f"\nParsed contents: {amount} {token}".replace("-", "\\-").replace("|", "\\|")
    else:
        message += "\nUNKNOWN APP"
        if len(data['contents']) == 4 and data['contents'][-1] == '0000000000000000000000000000000000000000000000000000000000000001':
          send_msg = False

    return message, send_msg

def check_and_update_notifications(message_id):
    with open('notifications.txt', 'a+') as file:
        file.seek(0)
        sent_notifications = file.read().splitlines()
        if message_id in sent_notifications:
            return False
        file.write(f"{message_id}\n")
    return True

async def notify(bot):
    while True:
        data = await asyncio.to_thread(fetch_data)
        for item in data[::-1]:
            message_id = f"{item['source_chain']} {item['destination_chain']} {item['nonce']} {item['status']}"
            if check_and_update_notifications(message_id):
                message, send_msg = format_message(item)
                print(message)
                if send_msg:
                    await bot.send_message(chat_id=CHANNEL_ID, text=message, parse_mode='MarkdownV2')
                    message = message.replace("\n", "\\-")
                    print(f"Sent to channel: {message}")
                    await asyncio.sleep(5)
                else:
                    print("Message not sent because it's the idiot's")
        await asyncio.sleep(60)  # Sleep for 1 minute


def parse_pending_filename(name):
    """Return (filename, 'start'|'stop', id) or None.

    The id is everything after the first underscore. Names ending in -sent.json
    are already published and are not pending.
    """
    if not name.endswith('.json') or name.endswith('-sent.json'):
        return None
    if name.startswith('start_'):
        kind = 'start'
        ident = name[len('start_'):-len('.json')]
    elif name.startswith('stop_'):
        kind = 'stop'
        ident = name[len('stop_'):-len('.json')]
    else:
        return None
    if not ident:
        return None
    return name, kind, ident


def list_pending():
    if not os.path.isdir(SIGNED_DIR):
        return []
    found = []
    for name in os.listdir(SIGNED_DIR):
        parsed = parse_pending_filename(name)
        if parsed is None:
            continue
        if not os.path.isfile(os.path.join(SIGNED_DIR, name)):
            continue
        found.append(parsed)
    found.sort(key=lambda item: item[0])
    return found


def encode_callback(kind, ident):
    """Compact callback_data: 'r' refresh, 's:<id>' start, 'p:<id>' stop.

    Returns None when the payload would exceed Telegram's 64-byte limit.
    """
    prefix = 's:' if kind == 'start' else 'p:'
    payload = prefix + ident
    if len(payload.encode('utf-8')) > CALLBACK_LIMIT:
        return None
    return payload


def decode_callback(data):
    if data == CALLBACK_REFRESH:
        return 'refresh', None
    if data.startswith('s:') and len(data) > 2:
        return 'start', data[2:]
    if data.startswith('p:') and len(data) > 2:
        return 'stop', data[2:]
    return None, None


def button_label(kind, ident):
    word = 'START' if kind == 'start' else 'STOP'
    return f'{word} {ident}'


def build_menu():
    pending = list_pending()
    rows = []
    skipped = []
    for filename, kind, ident in pending:
        label = button_label(kind, ident)
        data = encode_callback(kind, ident)
        # callback_data is limited to 64 bytes. Button text is not.
        if data is None:
            skipped.append(filename)
            continue
        rows.append([InlineKeyboardButton(label, callback_data=data)])

    if not pending:
        text = EMPTY_MENU_TEXT
    else:
        lines = [MENU_CAPTION]
        for filename in skipped:
            lines.append(f'Skipped {filename}')
        text = '\n'.join(lines)

    rows.append([InlineKeyboardButton('refresh', callback_data=CALLBACK_REFRESH)])
    return text, InlineKeyboardMarkup(rows)


def pending_path(kind, ident):
    """Absolute path of a pending file inside SIGNED_DIR, or None if it is not offerable."""
    if kind not in ('start', 'stop') or not ident:
        return None
    if '/' in ident or '\\' in ident or '\x00' in ident:
        return None
    filename = f'{kind}_{ident}.json'
    if filename.endswith('-sent.json') or parse_pending_filename(filename) is None:
        return None
    directory = os.path.abspath(SIGNED_DIR)
    path = os.path.abspath(os.path.join(directory, filename))
    try:
        if os.path.commonpath([directory, path]) != directory:
            return None
    except ValueError:
        return None
    return path


def sent_path(path):
    return path[:-len('.json')] + '-sent.json'


def status_lines(text):
    kept = []
    for line in text.splitlines():
        if line.startswith(('ACCEPTED ', 'REJECTED ', 'Refused:', 'FAILED:')):
            kept.append(line)
    return kept


def failure_text(out, err, returncode):
    """Error text that omits the CLI's event dump (content/author/tags/created_at)."""
    if err.strip():
        return err.strip()
    omitted = ('content:', 'author:', 'tags:', 'created_at:')
    kept = [line for line in out.splitlines() if line and not line.startswith(omitted)]
    if kept:
        return '\n'.join(kept)
    code = 'unknown' if returncode is None else returncode
    return f'FAILED: exit {code}'


def interpret_publish(returncode, stdout, stderr, timed_out):
    """Pick the admin-facing report. accepted is True only when a relay accepted."""
    out = stdout.decode('utf-8', errors='replace') if isinstance(stdout, bytes) else stdout
    err = stderr.decode('utf-8', errors='replace') if isinstance(stderr, bytes) else stderr
    lines = status_lines(out) + status_lines(err)
    accepted = any(line.startswith('ACCEPTED ') for line in lines)
    if lines:
        text = '\n'.join(lines)
    elif timed_out:
        if returncode is None:
            text = 'FAILED: timed out after 60s'
        else:
            text = f'FAILED: timed out after 60s (exit {returncode})'
        accepted = False
    else:
        text = failure_text(out, err, returncode)
        accepted = False
    if len(text) > 4000:
        text = text[:4000] + '\n…'
    return accepted, text


async def publish_signed(kind, path):
    command = 'publish-signed-start' if kind == 'start' else 'publish-signed-stop'
    python = os.path.join(CLI_DIR, 'venv', 'bin', 'python')
    try:
        proc = await asyncio.create_subprocess_exec(
            python,
            'cli.py',
            'control',
            command,
            os.path.abspath(path),
            cwd=CLI_DIR,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError as exc:
        return False, f'FAILED: could not start CLI: {exc}'

    communicate = asyncio.create_task(proc.communicate())
    timed_out = False
    try:
        try:
            await asyncio.wait_for(asyncio.shield(communicate), PUBLISH_TIMEOUT_SECONDS)
        except TimeoutError:
            timed_out = True
            with contextlib.suppress(ProcessLookupError, OSError):
                proc.kill()
            try:
                await asyncio.wait_for(communicate, 5)
            except TimeoutError:
                communicate.cancel()
                code = proc.returncode
                if code is None:
                    return False, 'FAILED: timed out after 60s'
                return False, f'FAILED: timed out after 60s (exit {code})'
        stdout, stderr = communicate.result()
    except asyncio.CancelledError:
        with contextlib.suppress(ProcessLookupError, OSError):
            proc.kill()
        communicate.cancel()
        raise
    except Exception as exc:
        with contextlib.suppress(ProcessLookupError, OSError):
            proc.kill()
        if not communicate.done():
            communicate.cancel()
        return False, f'FAILED: {exc}'
    return interpret_publish(proc.returncode, stdout, stderr, timed_out)


def admin_chat_id(update):
    chat = update.effective_chat
    if chat is None:
        print('Ignoring update with no chat id')
        return None
    if chat.id not in ADMIN_CHAT_IDS:
        print(f'Non-admin chat id: {chat.id}')
        return None
    return chat.id


async def send_menu(bot, chat_id):
    text, markup = build_menu()
    await bot.send_message(chat_id=chat_id, text=text, reply_markup=markup)


async def on_admin_message(update, context):
    chat_id = admin_chat_id(update)
    if chat_id is None:
        return
    await send_menu(context.bot, chat_id)


async def handle_callback(bot, chat_id, data):
    action, ident = decode_callback(data)
    if action in (None, 'refresh'):
        await send_menu(bot, chat_id)
        return

    path = pending_path(action, ident)
    if path is None or not os.path.isfile(path):
        shown = os.path.basename(path) if path else 'That file'
        await bot.send_message(chat_id=chat_id, text=f'{shown} is no longer pending.')
        await send_menu(bot, chat_id)
        return

    word = 'START' if action == 'start' else 'STOP'
    await bot.send_message(chat_id=chat_id, text=f'Sending {word} {ident} to relays...')
    accepted, report = await publish_signed(action, path)
    if report:
        await bot.send_message(chat_id=chat_id, text=report)
    if not accepted:
        return
    try:
        os.replace(path, sent_path(path))
    except OSError as exc:
        await bot.send_message(
            chat_id=chat_id,
            text=f'Published, but could not rename {os.path.basename(path)}: {exc}',
        )
    await send_menu(bot, chat_id)


async def on_admin_callback(update, context):
    query = update.callback_query
    chat_id = admin_chat_id(update)
    if chat_id is None:
        return
    try:
        await query.answer()
    except Exception as exc:
        print(f'Failed to answer callback: {exc}')
    async with publish_lock:
        await handle_callback(context.bot, chat_id, query.data or '')


def _on_notify_done(task):
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        traceback.print_exception(type(exc), exc, exc.__traceback__)
        os._exit(1)


async def post_init(application):
    global _notify_task
    _notify_task = asyncio.create_task(notify(application.bot), name='channel-notify')
    _notify_task.add_done_callback(_on_notify_done)


async def post_stop(application):
    if _notify_task is None:
        return
    _notify_task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await _notify_task


def main():
    application = (
        Application.builder()
        .token(TELEGRAM_BOT_TOKEN)
        .post_init(post_init)
        .post_stop(post_stop)
        .concurrent_updates(True)
        .build()
    )
    application.add_handler(MessageHandler(filters.ALL, on_admin_message))
    application.add_handler(CallbackQueryHandler(on_admin_callback))
    application.run_polling()

if __name__ == '__main__':
    main()

