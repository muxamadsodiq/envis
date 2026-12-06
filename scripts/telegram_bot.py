"""Accept Telegram subscriptions and send new monitor candidates to subscribers."""

from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from scripts.alerts import TelegramRejected, eligible, send, text_for


WELCOME = 'E.N.V.I.S. ogohlantirishlariga obuna bo‘ldingiz. Obunani bekor qilish uchun /stop yozing.'
STOPPED = 'E.N.V.I.S. ogohlantirishlari bekor qilindi. Qayta obuna bo‘lish uchun /start yozing.'
DEMO = (
    'E.N.V.I.S. | SINOV XABARI · tarixiy namuna\n'
    'Bo‘stonliq · BOS-02159 · 41.46102, 70.23710\n'
    'Xaritada ochish: https://www.openstreetmap.org/?mlat=41.46102&mlon=70.23710#map=16/41.46102/70.23710\n'
    'E.N.V.I.S. tafsilotlari: https://space.muhammadsodiq.com/?view=forest&area=district&candidate=BOS-02159\n'
    'Obunani bekor qilish uchun /stop yozing.'
)


def configure(db):
    db.executescript('''
        CREATE TABLE IF NOT EXISTS subscriptions (chat INTEGER PRIMARY KEY, since TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS deliveries (
            event TEXT NOT NULL, recipient INTEGER NOT NULL, status TEXT NOT NULL,
            PRIMARY KEY (event, recipient)
        );
        CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value INTEGER NOT NULL);
    ''')


def deliver_once(db, event, recipient, chat, message, deliver):
    with db:
        claim = db.execute('INSERT OR IGNORE INTO deliveries VALUES (?, ?, ?)',
                           (event, recipient, 'pending'))
    if not claim.rowcount:
        return
    try:
        deliver(chat, message)
    except TelegramRejected as error:
        with db:
            db.execute('DELETE FROM deliveries WHERE event = ? AND recipient = ?', (event, recipient))
            if str(error) == 'Telegram HTTP 403':
                db.execute('DELETE FROM subscriptions WHERE chat = ?', (chat,))
        raise
    with db:
        db.execute('UPDATE deliveries SET status = ? WHERE event = ? AND recipient = ?',
                   ('sent', event, recipient))


def handle_message(db, message, deliver, demo_key, today):
    chat = message.get('chat', {})
    chat_id = chat.get('id')
    if chat.get('type') != 'private' or not isinstance(chat_id, int) or chat_id <= 0:
        return
    fields = message.get('text', '').split(maxsplit=1)
    if not fields:
        return
    if fields[0] == '/start':
        with db:
            db.execute('INSERT OR IGNORE INTO subscriptions VALUES (?, ?)', (chat_id, today.isoformat()))
        if demo_key and fields[1:] == [demo_key]:
            deliver_once(db, 'demo:' + demo_key, 0, chat_id, DEMO, deliver)
        else:
            deliver(chat_id, WELCOME)
    elif fields[0] == '/stop':
        with db:
            db.execute('DELETE FROM subscriptions WHERE chat = ?', (chat_id,))
        deliver(chat_id, STOPPED)


def announce(db, events, deliver, today):
    subscriptions = db.execute('SELECT chat, since FROM subscriptions ORDER BY chat').fetchall()
    for event in events:
        if not eligible(event, today, days=14, minimum_area=0.1):
            continue
        for chat, since in subscriptions:
            if event['observed_at'][:10] < since:
                continue
            try:
                deliver_once(db, 'alert:' + event['id'], chat, chat, text_for(event), deliver)
            except TelegramRejected as error:
                if str(error) != 'Telegram HTTP 403':
                    raise


def poll(token, offset):
    request = Request(
        f'https://api.telegram.org/bot{token}/getUpdates',
        data=json.dumps({'offset': offset, 'timeout': 20, 'allowed_updates': ['message']}).encode(),
        headers={'Content-Type': 'application/json'},
    )
    try:
        with urlopen(request, timeout=28) as response:
            result = json.load(response)
    except HTTPError as error:
        raise RuntimeError(f'Telegram polling HTTP {error.code}') from None
    except (URLError, OSError, ValueError):
        raise RuntimeError('Telegram polling unavailable') from None
    if not result.get('ok'):
        raise RuntimeError('Telegram polling rejected')
    return result['result']


def main():
    run = Path('run')
    token = (run / 'telegram.token').read_text().strip()
    test_file = run / 'telegram-demo-key'
    demo_key = test_file.read_text().strip() if test_file.exists() else ''

    def deliver(chat, message):
        time.sleep(0.06)
        send(message, token, chat)

    with closing(sqlite3.connect(run / 'telegram-subscribers.sqlite')) as db:
        configure(db)
        start = db.execute("SELECT value FROM settings WHERE key = 'update_offset'").fetchone()
        offset = start[0] if start else 0
        while True:
            try:
                updates = poll(token, offset)
                today = datetime.now(ZoneInfo('Asia/Tashkent')).date()
                for update in updates:
                    try:
                        handle_message(db, update.get('message', {}), deliver, demo_key, today)
                    except (TelegramRejected, RuntimeError) as error:
                        print(f'Telegram command delivery: {error}', flush=True)
                    offset = update['update_id'] + 1
                    with db:
                        db.execute("INSERT OR REPLACE INTO settings VALUES ('update_offset', ?)", (offset,))
                feed = run / 'alerts-feed.json'
                if feed.exists():
                    announce(db, json.loads(feed.read_text()), deliver, today)
            except (TelegramRejected, RuntimeError, OSError, ValueError) as error:
                print(f'Telegram worker: {error}', flush=True)
                time.sleep(10)


if __name__ == '__main__':
    main()
