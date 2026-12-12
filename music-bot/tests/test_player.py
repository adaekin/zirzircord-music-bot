import asyncio
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import music
from music import SessionPlayer, Track, UserError


class FakeSource:
    def __init__(self):
        self.frames = 0

    async def capture_frame(self, frame):
        self.frames += 1
        await asyncio.sleep(0.001)

    def clear_queue(self):
        pass

    async def wait_for_playout(self):
        pass


class FakeVoice:
    closed = False
    channel_id = "v"

    def __init__(self):
        self.source = FakeSource()

    async def leave(self):
        self.closed = True


async def until(cond):
    async with asyncio.timeout(5):
        while not cond():
            await asyncio.sleep(0.005)


class PlayerCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.said = []
        self.sp = SessionPlayer(None, "s", self.said.append)
        self.sp.voice = FakeVoice()

        def fake_download(track):
            if not track.download:
                track.file = Path(self.tmp.name) / track.title
                track.file.write_bytes(b"x")
                track.download = asyncio.get_running_loop().create_future()
                track.download.set_result(track.file)

        p = mock.patch.object(music, "start_download", fake_download)
        p.start()
        self.addCleanup(p.stop)

    async def asyncTearDown(self):
        await self.sp.stop()

    def track(self, name):
        return Track(title=name, url=name, duration=100, requester="r")


class LoopTests(PlayerCase):
    def setUp(self):
        super().setUp()
        self.played = []
        self.finish = asyncio.Event()

        async def play(path):
            self.played.append(path.name)
            self.assertTrue(path.exists())
            while not self.finish.is_set() and not self.sp.skip_event.is_set():
                await asyncio.sleep(0.002)
            self.finish.clear()

        self.sp._play_file = play

    async def end_song(self):
        n = len(self.played)
        self.finish.set()
        await until(lambda: len(self.played) > n)

    async def start(self, *names):
        for n in names:
            self.sp.add(self.track(n))
        await until(lambda: self.played)

    async def test_song_loop_repeats_and_announces_once(self):
        await self.start("a", "b")
        self.sp.set_loop("song")
        await self.end_song()
        await self.end_song()
        self.assertEqual(self.played, ["a", "a", "a"])
        self.assertEqual(sum("Çalıyor" in s for s in self.said), 1)

    async def test_skip_turns_song_loop_off_and_deletes_file(self):
        await self.start("a", "b")
        self.sp.set_loop("song")
        self.sp.skip()
        await until(lambda: len(self.played) == 2)
        self.assertEqual((self.played[1], self.sp.loop_mode), ("b", "off"))
        self.assertFalse((Path(self.tmp.name) / "a").exists())

    async def test_queue_loop_cycles_including_skipped(self):
        await self.start("a", "b")
        self.sp.set_loop("queue")
        self.sp.skip()
        await until(lambda: len(self.played) == 2)
        await self.end_song()
        await self.end_song()
        self.assertEqual(self.played, ["a", "b", "a", "b"])

    async def test_stop_resets_loop_and_leaves_nothing(self):
        for mode in ("song", "queue"):
            self.played.clear()
            self.sp.voice = FakeVoice()
            await self.start("a", "b")
            self.sp.set_loop(mode)
            await self.sp.stop()
            self.assertEqual((self.sp.loop_mode, list(self.sp.queue), self.sp.current), ("off", [], None))
            self.assertEqual(list(Path(self.tmp.name).iterdir()), [])

    async def test_failed_song_is_not_repeated(self):
        async def broken(path):
            self.played.append(path.name)
            raise UserError("bozuk")

        self.sp._play_file = broken
        self.sp.current = self.track("z")
        self.sp.set_loop("song")
        self.sp.current = None
        self.sp.add(self.track("a"))
        await until(lambda: self.sp.loop_task.done())
        self.assertEqual((self.played, self.sp.loop_mode), (["a"], "off"))

    async def test_set_loop_needs_something_playing(self):
        with self.assertRaises(UserError):
            self.sp.set_loop("song")
        self.sp.set_loop("off")

    async def test_remove_and_shuffle(self):
        await self.start("a", "b", "c", "d")
        self.assertEqual(self.sp.remove(2).title, "c")
        self.assertEqual([t.title for t in self.sp.queue], ["b", "d"])
        for bad in (0, 3):
            with self.assertRaises(UserError):
                self.sp.remove(bad)
        with mock.patch("random.shuffle", lambda x: x.reverse()):
            self.sp.shuffle()
        self.assertEqual([t.title for t in self.sp.queue], ["d", "b"])
        self.assertIsNotNone(self.sp.queue[0].download)


class RealPlaybackTests(PlayerCase):
    """_play_file gerçek ffmpeg ile."""

    def setUp(self):
        super().setUp()
        self.wav = Path(self.tmp.name) / "tone.wav"
        subprocess.run([music.FFMPEG, "-v", "error", "-f", "lavfi", "-i", "sine=duration=1", str(self.wav)], check=True)

    async def test_pause_stops_frames_and_resume_continues(self):
        src = self.sp.voice.source
        self.sp.current = self.track("a")
        task = asyncio.create_task(self.sp._play_file(self.wav))
        await until(lambda: src.frames > 5)
        self.sp.pause()
        await asyncio.sleep(0.05)
        frozen = src.frames
        await asyncio.sleep(0.1)
        self.assertEqual(src.frames, frozen)
        self.assertAlmostEqual(self.sp.elapsed, frozen / 100)
        self.sp.resume()
        await asyncio.wait_for(task, 10)
        self.assertGreater(src.frames, 95)

    async def test_skip_while_paused_returns(self):
        self.sp.current = self.track("a")
        self.sp.pause()
        task = asyncio.create_task(self.sp._play_file(self.wav))
        await asyncio.sleep(0.05)
        self.sp.skip()
        await asyncio.wait_for(task, 5)

    async def test_unreadable_file_is_an_error(self):
        bad = Path(self.tmp.name) / "bad.mp3"
        bad.write_bytes(b"not audio")
        with self.assertRaises(UserError):
            await self.sp._play_file(bad)
