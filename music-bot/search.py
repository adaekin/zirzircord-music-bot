"""Birden çok kaynakta şarkı arama (YouTube, Spotify, SoundCloud). Yalnızca liste döndürür, indirmez."""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass

import aiohttp
import yt_dlp

from music import MAX_DURATION

log = logging.getLogger("search")

QUOTA = {"YouTube": 4, "Spotify": 3, "SoundCloud": 3}
TIMEOUT = 25  # saniye, kaynak başına


@dataclass
class Result:
    source: str
    title: str
    duration: int
    query: str  # -play'e verilecek link ya da arama metni


def _playable(duration) -> bool:
    return bool(duration) and 0 < duration <= MAX_DURATION


def _extract(target: str) -> list[dict]:
    opts = {"quiet": True, "no_warnings": True, "extract_flat": "in_playlist", "skip_download": True, "socket_timeout": 20}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(target, download=False)
    return [e for e in (info or {}).get("entries") or [] if e]


async def _ytdlp(source: str, prefix: str, term: str, n: int) -> list[Result]:
    # Uzun/canlı sonuçlar eleneceği için fazladan iste.
    entries = await asyncio.to_thread(_extract, f"{prefix}{n * 3}:{term}")
    found = [
        Result(source, e.get("title") or "?", int(e["duration"]), e.get("webpage_url") or e["url"])
        for e in entries
        if _playable(e.get("duration")) and (e.get("webpage_url") or e.get("url"))
    ]
    return found[:n]


def parse_spotify(data: dict) -> list[Result]:
    found = []
    for item in (data.get("tracks") or {}).get("items") or []:
        if not item:
            continue
        duration = int(item.get("duration_ms", 0) / 1000)
        if not _playable(duration):
            continue
        artists = ", ".join(a["name"] for a in item.get("artists", []))
        name = f"{artists} - {item['name']}" if artists else item["name"]
        # Spotify'dan ses alınamaz: aynı ad -play ile YouTube'da aranır.
        found.append(Result("Spotify", name, duration, name))
    return found


class Spotify:
    """Spotify katalog araması (client credentials; kullanıcı girişi gerekmez)."""

    def __init__(self, client_id: str, secret: str):
        self.auth = aiohttp.BasicAuth(client_id, secret)
        self.token = ""
        self.expires = 0.0

    async def search(self, term: str, n: int) -> list[Result]:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT), raise_for_status=True) as http:
            if time.monotonic() >= self.expires:
                async with http.post("https://accounts.spotify.com/api/token", auth=self.auth,
                                     data={"grant_type": "client_credentials"}) as res:
                    body = await res.json()
                self.token = body["access_token"]
                self.expires = time.monotonic() + body.get("expires_in", 3600) - 60
            # Geliştirme modunda limit en fazla 10.
            async with http.get("https://api.spotify.com/v1/search", headers={"Authorization": f"Bearer {self.token}"},
                                params={"q": term, "type": "track", "limit": str(min(10, n * 2))}) as res:
                return parse_spotify(await res.json())[:n]


async def search_all(term: str, spotify: Spotify | None) -> tuple[list[Result], list[str]]:
    """Sonuçlar (YouTube, Spotify, SoundCloud sırasıyla) ve eksik kaynaklar için notlar."""
    jobs = {"YouTube": _ytdlp("YouTube", "ytsearch", term, QUOTA["YouTube"])}
    notes = []
    if spotify:
        jobs["Spotify"] = spotify.search(term, QUOTA["Spotify"])
    else:
        notes.append("Spotify ayarlı değil.")
    jobs["SoundCloud"] = _ytdlp("SoundCloud", "scsearch", term, QUOTA["SoundCloud"])
    done = await asyncio.gather(*(asyncio.wait_for(j, TIMEOUT) for j in jobs.values()), return_exceptions=True)
    results: list[Result] = []
    for source, found in zip(jobs, done):
        if isinstance(found, BaseException):
            # Hata metni istek ayrıntısı içerebilir: yalnızca türünü (ve HTTP durumunu) yaz.
            log.warning("%s araması başarısız: %s %s", source, type(found).__name__, getattr(found, "status", ""))
            notes.append(f"{source} şu an aranamadı.")
        else:
            results += found
    return results, notes
