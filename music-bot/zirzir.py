"""ZirZirCord bot API'si için küçük istemci: REST (aiohttp), gateway (Socket.IO) ve ses (LiveKit).

Sunucudaki resmi bot platformunu kullanır (docs/bots.md): `Authorization: Bot <token>` ve
`X-ZZ-Client: bot/<sürüm>` başlıkları, gateway'de `auth: {token, client}`.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Awaitable, Callable

import aiohttp
import socketio
from livekit import rtc

log = logging.getLogger("zirzir")

CLIENT_ID = "bot/zirzir-muzik-1.0"
TOKEN_RE = re.compile(r"^zzb_[A-Za-z0-9_-]{43}$")

SAMPLE_RATE = 48_000
CHANNELS = 2
FRAME_SAMPLES = SAMPLE_RATE // 100  # 10 ms
FRAME_BYTES = FRAME_SAMPLES * CHANNELS * 2  # 16-bit


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code


class ZirZirClient:
    def __init__(self, api_url: str, token: str):
        if not TOKEN_RE.match(token):
            raise ValueError("Bu bir bot token'ına benzemiyor (zzb_ ile başlamalı).")
        self.api_url = api_url.rstrip("/")
        self.token = token
        self.http: aiohttp.ClientSession | None = None
        self.sio: socketio.AsyncClient | None = None
        self.user: dict | None = None
        self.sessions: dict[str, dict] = {}  # sessionId -> BotSessionAccess
        self.handlers: dict[str, list[Callable[[Any], Awaitable[None] | None]]] = {}
        self._stopping = False
        self._fatal: str | None = None
        self.ready = asyncio.Event()

    # ------------------------------------------------------------------ olaylar
    def on(self, event: str, fn: Callable[[Any], Awaitable[None] | None]):
        self.handlers.setdefault(event, []).append(fn)

    async def _emit(self, event: str, payload: Any):
        for fn in self.handlers.get(event, []):
            try:
                r = fn(payload)
                if asyncio.iscoroutine(r):
                    await r
            except Exception:  # bir handler hatası diğerlerini durdurmasın
                log.exception("'%s' işlenirken hata", event)

    # ------------------------------------------------------------------ REST
    async def request(self, method: str, path: str, body: Any = None) -> Any:
        if self.http is None:
            self.http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30))
        headers = {"authorization": f"Bot {self.token}", "x-zz-client": CLIENT_ID}
        # aiohttp gövdesiz POST'ta "application/octet-stream" gönderiyor, sunucu (Fastify) bunu
        # reddediyor (FST_ERR_CTP_INVALID_MEDIA_TYPE): gövde yoksa boş JSON gönder.
        if body is None and method.upper() in ("POST", "PUT", "PATCH"):
            body = {}
        for attempt in range(4):
            async with self.http.request(method, self.api_url + path, json=body, headers=headers) as res:
                text = await res.text()
                if res.ok:
                    if not text.strip():
                        return {}
                    return await res.json(content_type=None)
                if res.status in (429, 503) and attempt < 3:
                    try:
                        wait = float(res.headers.get("retry-after", "1"))
                    except ValueError:
                        wait = 1.0
                    await asyncio.sleep(min(wait, 30))
                    continue
                try:
                    data = await res.json(content_type=None)
                except Exception:
                    data = {}
                raise ApiError(res.status, (data or {}).get("error", f"http_{res.status}"), (data or {}).get("message", text[:200]))
        raise ApiError(429, "rate_limited", "Çok fazla istek")

    async def join(self, code: str) -> str:
        r = await self.request("POST", "/sessions/join", {"code": code})
        return r.get("status", "joined")

    async def set_commands(self, commands: list[dict]):
        return await self.request("PUT", "/bots/@me/commands", {"commands": commands})

    async def send(self, channel_id: str, content: str, reply_to: str | None = None):
        body = {"content": content[:1900]}
        if reply_to:
            body["replyToId"] = reply_to
        return await self.request("POST", f"/channels/{channel_id}/messages", body)

    async def respond(self, interaction_id: str, content: str, ephemeral: bool = False):
        return await self.request("POST", f"/interactions/{interaction_id}/respond", {"content": content[:1900], "ephemeral": ephemeral})

    async def voice_token(self, channel_id: str) -> dict:
        return await self.request("POST", f"/channels/{channel_id}/voice-token")

    def session_of(self, channel_id: str) -> dict | None:
        for s in self.sessions.values():
            if any(c["id"] == channel_id for c in s.get("channels", [])):
                return s
        return None

    # ------------------------------------------------------------------ gateway
    async def run_gateway(self):
        """Bağlanır ve bağlantı koparsa geri bağlanır. Sunucu botu kalıcı olarak reddederse çıkar."""
        delay = 1.0
        while not self._stopping:
            sio = socketio.AsyncClient(reconnection=True, reconnection_delay=1, reconnection_delay_max=30, logger=False, engineio_logger=False)
            self.sio = sio
            self._wire(sio)
            try:
                await sio.connect(self.api_url, auth={"token": self.token, "client": CLIENT_ID}, transports=["websocket"], wait_timeout=20)
                delay = 1.0
                await sio.wait()
            except socketio.exceptions.ConnectionError as e:
                msg = str(e)
                if any(k in msg for k in ("unauthorized", "bots_disabled", "app_required", "bad_origin")):
                    self._fatal = msg
                    log.error("Sunucu botu reddetti: %s (token doğru mu, sunucuda botlar açık mı?)", msg)
                    return
                log.warning("Gateway'e bağlanılamadı: %s", msg)
            if self._fatal or self._stopping:
                return
            log.info("Gateway bağlantısı koptu, %.0f sn sonra tekrar denenecek…", delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30)

    def _wire(self, sio: socketio.AsyncClient):
        @sio.on("bot:ready")
        async def _ready(p):
            self.user = p["user"]
            self.sessions = {s["sessionId"]: s for s in p["sessions"]}
            self.ready.set()
            await self._emit("ready", p)

        @sio.on("bot:session")
        async def _session(p):
            self.sessions[p["sessionId"]] = p
            await self._emit("session_update", p)

        @sio.on("bot:session_removed")
        async def _removed(p):
            self.sessions.pop(p["sessionId"], None)
            await self._emit("session_remove", p)

        @sio.on("bot:error")
        async def _err(p):
            self._fatal = p.get("error", "error")
            log.error("Sunucu bağlantıyı kapatıyor: %s", p.get("message"))

        for server_ev, local_ev in (("command:invoke", "command"), ("voice:state", "voice_state"), ("message:new", "message")):
            def make(ev):
                async def h(p):
                    await self._emit(ev, p)
                return h
            sio.on(server_ev, make(local_ev))

    async def close(self):
        self._stopping = True
        if self.sio:
            try:
                await self.sio.disconnect()
            except Exception:
                pass
        if self.http:
            await self.http.close()


class VoiceConnection:
    """Bir ses kanalındaki bot: tek bir mikrofon izi yayınlar ve PCM gönderir."""

    def __init__(self, room: rtc.Room, channel_id: str, source: rtc.AudioSource):
        self.room = room
        self.channel_id = channel_id
        self.source = source
        self.closed = False
        self.on_disconnect: Callable[[str], None] | None = None

    @classmethod
    async def join(cls, client: ZirZirClient, channel_id: str) -> "VoiceConnection":
        t = await client.voice_token(channel_id)
        room = rtc.Room()
        await room.connect(t["url"], t["token"], rtc.RoomOptions(auto_subscribe=False))
        source = rtc.AudioSource(SAMPLE_RATE, CHANNELS)
        vc = cls(room, channel_id, source)
        try:
            track = rtc.LocalAudioTrack.create_audio_track("muzik", source)
            opts = rtc.TrackPublishOptions()
            opts.source = rtc.TrackSource.SOURCE_MICROPHONE
            await room.local_participant.publish_track(track, opts)
        except Exception:
            await room.disconnect()
            raise

        @room.on("disconnected")
        def _dc(reason=None):
            if not vc.closed:
                vc.closed = True
                if vc.on_disconnect:
                    vc.on_disconnect(str(reason))

        return vc

    def participant_ids(self) -> list[str]:
        return [p.identity for p in self.room.remote_participants.values()]

    async def leave(self):
        if self.closed:
            return
        self.closed = True
        try:
            await self.source.aclose()
        except Exception:
            pass
        try:
            await self.room.disconnect()
        except Exception:
            pass
