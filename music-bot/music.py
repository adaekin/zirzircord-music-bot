"""Şarkı bulma/indirme (yt-dlp → mp3) ve çalma (ffmpeg → 48 kHz stereo PCM → LiveKit)."""
from __future__ import annotations

import asyncio
import logging
import os
import random
import re
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import imageio_ffmpeg
import yt_dlp
from livekit import rtc

from zirzir import CHANNELS, FRAME_BYTES, FRAME_SAMPLES, SAMPLE_RATE, VoiceConnection, ZirZirClient

log = logging.getLogger("music")

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()  # venv içindeki ffmpeg
DOWNLOAD_DIR = Path(__file__).resolve().parent / "downloads"
MAX_QUEUE = 10          # sırada bekleyen en fazla şarkı (çalan hariç)
MAX_DURATION = 10 * 60  # saniye: 10 dakikadan uzun şarkılar reddedilir
IDLE_LEAVE_SECONDS = 120  # sıra bitince bu kadar bekleyip ses kanalından çık
URL_RE = re.compile(r"^https?://\S+$", re.I)


class UserError(Exception):
    """Kullanıcıya olduğu gibi gösterilecek hata."""


def fmt_time(sec: float | int | None) -> str:
    if not sec:
        return "?:??"
    sec = int(sec)
    return f"{sec // 60}:{sec % 60:02d}"


@dataclass
class Track:
    title: str
    url: str
    duration: int
    requester: str
    file: Path | None = None
    discarded: bool = False
    download: asyncio.Task | None = field(default=None, repr=False)

    def label(self) -> str:
        return f"**{self.title}** [{fmt_time(self.duration)}]"

    def discard(self):
        """Artık çalınmayacak: dosyasını sil (indirme sürüyorsa bitince silinir)."""
        self.discarded = True
        delete_file(self.file)


def delete_file(path: Path | None):
    if not path:
        return
    for _ in range(5):
        try:
            path.unlink(missing_ok=True)
            return
        except PermissionError:  # Windows: ffmpeg dosyayı yeni bıraktıysa
            import time
            time.sleep(0.2)
    log.warning("Silinemedi: %s", path)


def clean_download_dir():
    DOWNLOAD_DIR.mkdir(exist_ok=True)
    for f in DOWNLOAD_DIR.iterdir():
        if f.is_file():
            delete_file(f)


# ---------------------------------------------------------------- yt-dlp
_BASE_OPTS = {
    "quiet": True,
    "no_warnings": True,
    "noplaylist": True,
    "ffmpeg_location": FFMPEG,
    "socket_timeout": 20,
    "noprogress": True,
}


def _resolve_sync(query: str) -> dict:
    target = query if URL_RE.match(query) else f"ytsearch1:{query}"
    with yt_dlp.YoutubeDL({**_BASE_OPTS, "skip_download": True}) as ydl:
        info = ydl.extract_info(target, download=False)
    if info and info.get("_type") == "playlist":
        entries = [e for e in (info.get("entries") or []) if e]
        if not entries:
            raise UserError(f"Sonuç bulunamadı: {query}")
        info = entries[0]
    if not info:
        raise UserError(f"Sonuç bulunamadı: {query}")
    return info


async def resolve(query: str, requester: str) -> Track:
    try:
        info = await asyncio.to_thread(_resolve_sync, query)
    except UserError:
        raise
    except yt_dlp.utils.DownloadError as e:
        raise UserError(f"Bulunamadı / açılamadı: {str(e).replace('ERROR: ', '')[:200]}")
    if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
        raise UserError("Canlı yayınlar çalınamıyor.")
    duration = int(info.get("duration") or 0)
    title = info.get("title") or query
    if not duration:
        raise UserError(f"Süresi bilinmeyen içerik çalınamıyor: {title}")
    if duration > MAX_DURATION:
        raise UserError(f"**{title}** {fmt_time(duration)} uzunluğunda; en fazla {MAX_DURATION // 60} dakikalık şarkılar çalınabilir.")
    url = info.get("webpage_url") or info.get("original_url") or info.get("url")
    return Track(title=title, url=url, duration=duration, requester=requester)


def _download_sync(track: Track, base: Path) -> Path:
    url = track.url
    opts = {
        **_BASE_OPTS,
        "format": "bestaudio/best",
        "outtmpl": str(base) + ".%(ext)s",
        "max_filesize": 100 * 1024 * 1024,
        "match_filter": yt_dlp.utils.match_filter_func(f"duration <= {MAX_DURATION}"),
        "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}],
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([url])
    mp3 = base.with_suffix(".mp3")
    if track.discarded:  # bu arada /stop veya /skip geldiyse indirileni hemen sil
        for f in base.parent.glob(base.name + ".*"):
            delete_file(f)
        raise UserError("İptal edildi.")
    if not mp3.exists():
        raise UserError("İndirme başarısız oldu.")
    return mp3


def start_download(track: Track):
    """mp3 indirmesini başlatır (zaten başladıysa bir şey yapmaz)."""
    if track.download:
        return

    async def run():
        base = DOWNLOAD_DIR / uuid.uuid4().hex
        try:
            path = await asyncio.to_thread(_download_sync, track, base)
        except yt_dlp.utils.DownloadError as e:
            for f in DOWNLOAD_DIR.glob(base.name + ".*"):
                delete_file(f)
            raise UserError(f"İndirilemedi: {str(e).replace('ERROR: ', '')[:200]}")
        except BaseException:
            for f in DOWNLOAD_DIR.glob(base.name + ".*"):
                delete_file(f)
            raise
        track.file = path
        if track.discarded:
            delete_file(path)
        return path

    track.download = asyncio.create_task(run())
    track.download.add_done_callback(lambda t: t.cancelled() or t.exception())  # "never retrieved" uyarısı olmasın


# ---------------------------------------------------------------- oynatıcı
class SessionPlayer:
    """Bir oturumun (sunucunun) kuyruğu, ses bağlantısı ve çalma döngüsü."""

    def __init__(self, client: ZirZirClient, session_id: str, announce: Callable[[str], None]):
        self.client = client
        self.session_id = session_id
        self.announce = announce
        self.voice: VoiceConnection | None = None
        self.queue: deque[Track] = deque()
        self.current: Track | None = None
        self.loop_task: asyncio.Task | None = None
        self.skip_event = asyncio.Event()
        self.idle_task: asyncio.Task | None = None
        self.lock = asyncio.Lock()
        self.loop_mode = "off"  # off | song | queue
        self.paused = False
        self.frames = 0         # çalan şarkıdan gönderilen 10 ms'lik çerçeve sayısı

    # -- ses kanalı
    async def ensure_voice(self, channel_id: str):
        async with self.lock:
            if self.voice and not self.voice.closed:
                if self.voice.channel_id == channel_id or self.current:
                    return
                await self.voice.leave()
            vc = await VoiceConnection.join(self.client, channel_id)
            vc.on_disconnect = lambda reason, vc=vc: self._on_voice_lost(vc, reason)
            self.voice = vc

    def _on_voice_lost(self, vc: VoiceConnection, reason: str):
        if self.voice is not vc:
            return
        log.info("Ses bağlantısı kapandı (%s)", reason)
        asyncio.create_task(self.stop(leave=False, announce_text="🔌 Ses kanalından çıkarıldım, müzik durdu."))

    # -- kuyruk
    def add(self, track: Track) -> int:
        """Şarkıyı ekler; 0 = hemen çalacak, n = sıradaki yeri."""
        if len(self.queue) >= MAX_QUEUE:
            raise UserError(f"Sıra dolu (en fazla {MAX_QUEUE} şarkı).")
        self.queue.append(track)
        self._cancel_idle()
        if self.loop_task is None or self.loop_task.done():
            if self.queue[0] is track:
                start_download(track)
            self.loop_task = asyncio.create_task(self._loop())
            return 0 if self.current is None else len(self.queue)
        if self.queue[0] is track:
            start_download(track)  # bir sonraki şarkıyı önceden indir
        return len(self.queue)

    async def _loop(self):
        repeating: Track | None = None  # şarkı loop'unda yeniden çalınan (tekrar duyurulmaz)
        try:
            while self.queue:
                track = self.queue.popleft()
                self.current = track
                self.skip_event.clear()
                self.paused = False
                self.frames = 0
                ok = False  # hata vermeden bitti ya da geçildi: loop'ta tekrar çalınabilir
                try:
                    start_download(track)
                    if self.queue:
                        start_download(self.queue[0])
                    path = await track.download
                    if not (track.discarded or self.skip_event.is_set()):
                        if track is not repeating:
                            self.announce(f"▶️ Çalıyor: {track.label()} — isteyen: {track.requester}")
                        await self._play_file(path)
                    ok = True
                except UserError as e:
                    self.announce(f"⚠️ {e}")
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    log.exception("Çalma hatası")
                    self.announce(f"⚠️ **{track.title}** çalınamadı: {e}")
                finally:
                    repeating = None
                    if ok and self.loop_mode == "song":
                        repeating = track
                        self.queue.appendleft(track)
                    elif ok and self.loop_mode == "queue":
                        self.queue.append(track)
                    else:
                        if self.loop_mode == "song":
                            self.loop_mode = "off"  # hatalı şarkının loop'u sonrakine geçmesin
                        track.discard()  # şarkı bitti/geçildi: mp3'ü sil
                    self.current = None
        finally:
            self.current = None
            if not self.queue:
                self.loop_mode = "off"
                self._schedule_idle()

    async def _play_file(self, path: Path):
        vc = self.voice
        if not vc or vc.closed:
            raise UserError("Ses kanalında değilim.")
        proc = await asyncio.create_subprocess_exec(
            FFMPEG, "-v", "error", "-nostdin", "-i", str(path),
            "-f", "s16le", "-ac", str(CHANNELS), "-ar", str(SAMPLE_RATE), "pipe:1",
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
        sent = 0
        try:
            assert proc.stdout
            while not self.skip_event.is_set() and not vc.closed:
                if self.paused:
                    await asyncio.sleep(0.02)
                    continue
                try:
                    chunk = await proc.stdout.readexactly(FRAME_BYTES)
                except asyncio.IncompleteReadError as e:
                    chunk = e.partial + bytes(FRAME_BYTES - len(e.partial)) if e.partial else b""
                    if chunk:
                        await vc.source.capture_frame(rtc.AudioFrame(chunk, SAMPLE_RATE, CHANNELS, FRAME_SAMPLES))
                    break
                await vc.source.capture_frame(rtc.AudioFrame(chunk, SAMPLE_RATE, CHANNELS, FRAME_SAMPLES))
                sent += 1
                self.frames = sent
            if not sent and not self.skip_event.is_set() and not vc.closed:
                raise UserError("Ses dosyası okunamadı.")  # loop'ta sonsuz tekrarı da önler
            if self.skip_event.is_set() or vc.closed:
                vc.source.clear_queue()
            else:
                await vc.source.wait_for_playout()
        finally:
            if proc.returncode is None:
                proc.kill()
            # Borudaki kalan çıktıyı boşalt: okunmamış boru varken proc.wait() takılabiliyor
            # (o zaman şarkı bitmiş sayılmaz ve mp3 silinmez).
            try:
                async with asyncio.timeout(5):
                    while proc.stdout and await proc.stdout.read(65536):
                        pass
                    await proc.wait()
            except TimeoutError:
                log.warning("ffmpeg kapanmayı beklerken zaman aşımı")

    # -- komutlar
    @property
    def elapsed(self) -> float:
        return self.frames / 100

    def set_loop(self, mode: str):
        if mode == "song" and not self.current:
            raise UserError("Şu an çalan bir şey yok.")
        if mode == "queue" and not (self.current or self.queue):
            raise UserError("Sıra boş.")
        self.loop_mode = mode

    def pause(self):
        if not self.current:
            raise UserError("Şu an çalan bir şey yok.")
        self.paused = True

    def resume(self):
        if not self.paused:
            raise UserError("Duraklatılmış bir şey yok.")
        self.paused = False

    def remove(self, position: int) -> Track:
        """Sıradaki `position` numaralı (1'den başlar) şarkıyı siler."""
        if not 1 <= position <= len(self.queue):
            raise UserError("Sırada o numarada şarkı yok.")
        track = self.queue[position - 1]
        del self.queue[position - 1]
        track.discard()
        self._prefetch()
        return track

    def shuffle(self):
        if len(self.queue) < 2:
            raise UserError("Karıştırmak için sırada en az 2 şarkı olmalı.")
        items = list(self.queue)
        random.shuffle(items)
        self.queue = deque(items)
        self._prefetch()

    def _prefetch(self):
        if self.queue and self.current:
            start_download(self.queue[0])

    def skip(self) -> Track | None:
        cur = self.current
        if cur:
            if self.loop_mode == "song":
                self.loop_mode = "off"
            self.paused = False
            self.skip_event.set()
            if self.voice and not self.voice.closed:
                self.voice.source.clear_queue()
        return cur

    async def stop(self, leave: bool = True, announce_text: str | None = None):
        self.loop_mode = "off"  # döngü, iptal edilen şarkıyı sıraya geri koymasın
        self.paused = False
        for t in self.queue:
            t.discard()
        self.queue.clear()
        self.skip_event.set()
        if self.loop_task and not self.loop_task.done():
            self.loop_task.cancel()
            try:
                await self.loop_task
            except (asyncio.CancelledError, Exception):
                pass
        self.loop_task = None
        if self.current:
            self.current.discard()
            self.current = None
        self._cancel_idle()
        if leave and self.voice:
            async with self.lock:
                await self.voice.leave()
        self.voice = None
        if announce_text:
            self.announce(announce_text)

    # -- boşta kalınca çık
    def _schedule_idle(self):
        self._cancel_idle()

        async def later():
            await asyncio.sleep(IDLE_LEAVE_SECONDS)
            if not self.queue and not self.current and self.voice:
                async with self.lock:
                    await self.voice.leave()
                    self.voice = None

        self.idle_task = asyncio.create_task(later())

    def _cancel_idle(self):
        if self.idle_task and not self.idle_task.done():
            self.idle_task.cancel()
        self.idle_task = None
