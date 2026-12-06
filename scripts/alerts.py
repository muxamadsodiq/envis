"""Send selected new forest-loss candidates once to a configured Telegram chat."""
import argparse
from datetime import date, timedelta
import json
import math
import os
from pathlib import Path
import sqlite3
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class TelegramRejected(Exception):
    """Telegram returned a definite rejection."""


def eligible(event, now, days, minimum_area):
    """Historical or incomplete evidence never qualifies for a live alert."""
    try:
        observed = date.fromisoformat(event['observed_at'][:10])
        area = float(event['area_ha'])
        coverage = float(event['clear_coverage'])
        lon, lat = map(float, event['coordinates'])
        scenes = event['scene_ids']
        identifier = event['id']
    except (KeyError, ValueError, TypeError):
        return False
    return (
        isinstance(identifier, str) and bool(identifier.strip())
        and event.get('status') == 'candidate'
        and now - timedelta(days=days) <= observed <= now
        and math.isfinite(area) and area >= minimum_area and 0.75 <= coverage <= 1
        and 55 <= lon <= 74 and 37 <= lat <= 46
        and isinstance(scenes, list) and len({scene for scene in scenes if isinstance(scene, str) and scene}) >= 2
    )


def text_for(event):
    lon, lat = map(float, event['coordinates'])
    return (f"E.N.V.I.S. | Candidate forest loss\n"
            f"{event['id']} · {event['observed_at'][:10]} · {float(event['area_ha']):.2f} ha\n"
            f"{lat:.5f}, {lon:.5f}\n"
            f"https://www.openstreetmap.org/?mlat={lat:.5f}&mlon={lon:.5f}#map=15/{lat:.5f}/{lon:.5f}\n"
            "Review the latest optical observations and local evidence before assigning a cause.")


def send(message, bot, chat):
    request = Request(f'https://api.telegram.org/bot{bot}/sendMessage',
                      data=json.dumps({'chat_id': chat, 'text': message,
                                       'link_preview_options': {'is_disabled': True}}).encode(),
                      headers={'Content-Type': 'application/json'})
    try:
        with urlopen(request, timeout=12) as response:
            result = json.load(response)
    except HTTPError as error:
        if error.code in (400, 401, 403, 404, 429):
            raise TelegramRejected(f'Telegram HTTP {error.code}') from None
        raise RuntimeError(f'Telegram HTTP {error.code}; delivery is uncertain') from None
    except (URLError, OSError, ValueError):
        raise RuntimeError('Telegram did not confirm delivery') from None
    if not result.get('ok'):
        raise TelegramRejected('Telegram rejected the message')


def process(events, state, *, deliver=None, today=None, maximum_age=14, minimum_area=0.1):
    today = today or date.today()
    if deliver is None:
        return [(event['id'], text_for(event)) for event in events if eligible(event, today, maximum_age, minimum_area)]
    state.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(state) as db:
        db.execute('CREATE TABLE IF NOT EXISTS alerts (id TEXT PRIMARY KEY, state TEXT NOT NULL)')
        sent = []
        for event in events:
            if not eligible(event, today, maximum_age, minimum_area):
                continue
            identifier = event['id']
            cursor = db.execute("INSERT OR IGNORE INTO alerts VALUES (?, 'pending')", (identifier,))
            db.commit()
            if not cursor.rowcount:
                continue
            try:
                deliver(text_for(event))
            except TelegramRejected:
                db.execute('DELETE FROM alerts WHERE id = ?', (identifier,))
                db.commit()
                raise
            # Retain an uncertain dispatch for review rather than retrying a possible duplicate.
            db.execute("UPDATE alerts SET state = 'sent' WHERE id = ?", (identifier,))
            db.commit()
            sent.append(identifier)
    return sent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('feed', type=Path, help='JSON list of candidates with dated source observations')
    parser.add_argument('--state', type=Path, default=Path('run/alerts.sqlite'))
    parser.add_argument('--send', action='store_true')
    args = parser.parse_args()
    bot, chat = os.getenv('FALAKUS_TELEGRAM_TOKEN'), os.getenv('FALAKUS_TELEGRAM_CHAT')
    if args.send and not (bot and chat):
        parser.error('Set the bot token and authorized recipient ID in the environment')
    deliver = (lambda message: send(message, bot, chat)) if args.send else None
    events = json.loads(args.feed.read_text())
    print(json.dumps(process(events, args.state, deliver=deliver), ensure_ascii=False))


if __name__ == '__main__':
    main()
