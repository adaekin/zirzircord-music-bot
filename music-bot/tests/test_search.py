import unittest
from unittest import mock

import search
from search import Result


def entry(i, duration=100, **extra):
    return {"title": f"t{i}", "duration": duration, "url": f"https://x/{i}", **extra}


class FakeSpotify:
    def __init__(self, fail=False):
        self.fail = fail

    async def search(self, term, n):
        if self.fail:
            raise RuntimeError("boom")
        return [Result("Spotify", f"s{i}", 100, f"a - s{i}") for i in range(n)]


class SearchTests(unittest.IsolatedAsyncioTestCase):
    def patch(self, entries=None):
        return mock.patch.object(search, "_extract", lambda target: entries or [entry(i) for i in range(20)])

    async def test_quota_4_3_3(self):
        with self.patch():
            results, notes = await search.search_all("duman", FakeSpotify())
        self.assertEqual([r.source for r in results], ["YouTube"] * 4 + ["Spotify"] * 3 + ["SoundCloud"] * 3)
        self.assertEqual(notes, [])

    async def test_long_and_unknown_duration_filtered(self):
        with self.patch([entry(1, 601), entry(2, None), entry(3, 600.0), entry(4, 30, webpage_url="https://sc/4")]):
            results, _ = await search.search_all("duman", None)
        self.assertEqual([r.title for r in results], ["t3", "t4", "t3", "t4"])
        self.assertEqual(results[1].query, "https://sc/4")  # webpage_url önceliklidir

    async def test_missing_or_failing_spotify_is_noted(self):
        with self.patch():
            results, notes = await search.search_all("duman", None)
            self.assertEqual(len(results), 7)
            self.assertIn("Spotify", notes[0])
            with self.assertLogs("search", "WARNING"):
                results, notes = await search.search_all("duman", FakeSpotify(fail=True))
        self.assertEqual(len(results), 7)
        self.assertIn("Spotify", notes[0])

    def test_spotify_items_become_queries(self):
        items = [{"name": "Yürek", "artists": [{"name": "Duman"}], "duration_ms": 284000},
                 {"name": "uzun", "artists": [{"name": "x"}], "duration_ms": 700000}]
        self.assertEqual(search.parse_spotify({"tracks": {"items": items}}),
                         [Result("Spotify", "Duman - Yürek", 284, "Duman - Yürek")])
