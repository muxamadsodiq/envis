import sqlite3
import unittest
from datetime import date

from scripts.telegram_bot import announce, configure, handle_message


class TelegramBotTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        configure(self.db)
        self.sent = []
        self.today = date(2026, 12, 6)

    def deliver(self, chat, message):
        self.sent.append((chat, message))

    def handle(self, chat, command, *, kind='private'):
        handle_message(self.db, {'chat': {'id': chat, 'type': kind}, 'text': command},
                       self.deliver, 'demo_key', self.today)

    def test_demo_link_delivers_one_sample_to_its_private_chat(self):
        self.handle(21, '/start demo_key', kind='group')
        self.handle(22, '/start')
        self.handle(23, '/start demo_key')
        self.handle(24, '/start demo_key')

        demos = [(chat, text) for chat, text in self.sent if 'SINOV XABARI' in text]
        self.assertEqual([chat for chat, _ in demos], [23])
        self.assertIn('41.46102, 70.23710', demos[0][1])
        self.assertIn('https://www.openstreetmap.org/', demos[0][1])

    def test_alerts_go_once_to_each_active_subscriber(self):
        self.handle(21, '/start')
        self.handle(22, '/start')
        self.handle(23, '/start')
        self.handle(22, '/stop')
        self.sent.clear()
        event = dict(id='BOS-LIVE', status='candidate', observed_at='2026-12-06', area_ha=0.42,
                     clear_coverage=0.9, coordinates=[70.2, 41.4], scene_ids=['S2A', 'S2B'])
        before_join = dict(event, id='BOS-OLD', observed_at='2026-12-05')
        cloudy = dict(event, id='BOS-CLOUD', clear_coverage=0.2)

        for _ in range(2):
            announce(self.db, [event, before_join, cloudy], self.deliver, self.today)

        self.assertEqual([chat for chat, _ in self.sent], [21, 23])
        self.assertTrue(all('BOS-LIVE' in text for _, text in self.sent))
