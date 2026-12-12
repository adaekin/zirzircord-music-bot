import asyncio
import unittest
from unittest import mock

import main
import music
import search
from music import Track
from search import Result


class FakeClient:
    user = {"id": "bot"}
    sessions = {}

    def __init__(self):
        self.sent = []

    def on(self, *a):
        pass

    def session_of(self, channel_id):
        return {"sessionId": "s"}

    async def send(self, channel_id, text, reply_to=None):
        self.sent.append(text)

    async def request(self, *a):
        return {"members": []}


class CommandTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = FakeClient()
        self.bot = main.MusicBot(self.client)
        self.played = []
        self.results = [Result("YouTube", "bir", 100, "https://x/1"), Result("Spotify", "iki", 200, "a - iki")]
        self.now = 1000.0

        async def fake_search(term, spotify):
            return self.results, ["Spotify yok"]

        async def fake_play(session_id, user, query, reply):
            self.played.append(query)

        for p in (mock.patch.object(search, "search_all", fake_search),
                  mock.patch.object(main.time, "monotonic", lambda: self.now)):
            p.start()
            self.addCleanup(p.stop)
        self.bot.play = fake_play

    async def say(self, content, author="u", channel="c"):
        self.client.sent.clear()
        await self.bot.on_message({"content": content, "authorId": author, "channelId": channel, "id": "m"})
        return "\n".join(self.client.sent)

    async def test_s_searches_and_number_selects(self):
        out = await self.say("-s duman")
        for part in ("1. [YouTube] bir [1:40]", "2. [Spotify] iki [3:20]", "Spotify yok"):
            self.assertIn(part, out)
        await self.say("2", author="other")
        await self.say("2", channel="other")
        self.assertEqual(self.played, [])
        await self.say("2")
        await self.say("2")
        self.assertEqual(self.played, ["a - iki"])

    async def test_selection_expires_and_range(self):
        await self.say("-search duman")
        self.assertIn("1-2", await self.say("9"))
        self.now += 61
        self.assertEqual(await self.say("1"), "")
        self.assertEqual(self.played, [])

    async def test_failed_selection_can_be_retried(self):
        await self.say("-s duman")

        async def fail(*a):
            raise music.UserError("Önce bir ses kanalına katıl")

        ok, self.bot.play = self.bot.play, fail
        self.assertIn("ses kanalına", await self.say("1"))
        self.bot.play = ok
        await self.say("1")
        self.assertEqual(self.played, ["https://x/1"])

    async def test_n_skips_and_s_needs_term(self):
        self.assertIn("Şu an çalan bir şey yok", await self.say("-n"))
        self.assertIn("-search", await self.say("-s"))

    async def test_help_queue_loop_np(self):
        out = await self.say("-help")
        for cmd in ("-play", "-search", "-skip", "-stop", "-queue", "-loop", "-np", "-pause", "-resume", "-remove", "-shuffle"):
            self.assertIn(cmd, out)
        sp = self.bot.player("s")
        sp.current = Track("a", "a", 100, "r")
        sp.queue.append(Track("b", "b", 50, "r"))
        self.assertIn("şarkı", await self.say("-loop song"))
        out = await self.say("-q")
        self.assertIn("Toplam: 2:30", out)
        self.assertIn("Loop: şarkı", out)
        self.assertIn("0:00 / 1:40", await self.say("-np"))
        self.assertIn("Kullanım", await self.say("-loop xyz"))
        self.assertIn("Kullanım", await self.say("-remove x"))
        self.assertIn("b", await self.say("-remove 1"))
