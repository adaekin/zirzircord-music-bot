"""ZirZirCord müzik botu.

Çalıştır:  venv\\Scripts\\python.exe main.py   (ya da baslat.bat)

İlk açılışta bot token'ını ve sunucu adresini sorar (config.json'a kaydeder), her açılışta da
hangi oturuma (davet koduna) katılacağını sorar. Komutlar (oturumdaki herhangi bir yazı kanalında,
normal mesaj olarak):
  -play <link veya şarkı adı>   çal / sıraya ekle (sıra en fazla 10, şarkı en fazla 10 dk)
  -search <ad>                  YouTube, Spotify, SoundCloud'da ara; numarayla seç
  -help                         bütün komutlar
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sys
import time
from pathlib import Path

from livekit import rtc

import music
import search
from music import MAX_DURATION, MAX_QUEUE, SessionPlayer, UserError, fmt_time
from zirzir import TOKEN_RE, ApiError, ZirZirClient

# Emojiler eski Windows konsollarında / yönlendirilmiş çıktıda hata vermesin.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "config.json"
DEFAULT_API = "https://api.yagizylldrm.dev"
PREFIX = "-"
NEEDED_SCOPES = ("messages.read", "messages.write", "voice.connect", "voice.speak")
SELECT_SECONDS = 60  # arama sonucundan seçim süresi
ALIASES = {"p": "play", "s": "search", "n": "skip", "q": "queue"}
COMMANDS = ("play", "search", "skip", "stop", "queue", "loop", "np", "pause", "resume", "remove", "shuffle", "help")
COMMAND_RE = re.compile(rf"^{re.escape(PREFIX)}({'|'.join([*COMMANDS, *ALIASES])})(?:\s+(.*))?$", re.S | re.I)
LOOP_NAMES = {"off": "kapalı", "song": "şarkı", "queue": "sıra"}
HELP = "\n".join([
    f"**{PREFIX}play** <link/ad> ({PREFIX}p): çal ya da sıraya ekle",
    f"**{PREFIX}search** <ad> ({PREFIX}s): ara, numarayla seç",
    f"**{PREFIX}skip** ({PREFIX}n): sonraki şarkı",
    f"**{PREFIX}stop**: durdur, sırayı temizle",
    f"**{PREFIX}pause** / **{PREFIX}resume**: duraklat / devam et",
    f"**{PREFIX}loop** song|queue|off: tekrarla",
    f"**{PREFIX}np**: çalan şarkı",
    f"**{PREFIX}queue** ({PREFIX}q): sırayı göster",
    f"**{PREFIX}remove** <no>: sıradan sil",
    f"**{PREFIX}shuffle**: sırayı karıştır",
    f"**{PREFIX}help**: bu liste",
])

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
for noisy in ("livekit", "socketio", "engineio", "aiohttp"):
    logging.getLogger(noisy).setLevel(logging.WARNING)
log = logging.getLogger("bot")


# ---------------------------------------------------------------- ayarlar
def load_config() -> dict:
    cfg: dict = {}
    if CONFIG.exists():
        try:
            cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            print("config.json okunamadı, yeniden soracağım.")
    changed = False
    # Sunucuda (systemd) etkileşimsiz çalışmak için ortam değişkenleri config.json'a göre önceliklidir.
    env_url, env_token = os.environ.get("ZZ_API_URL", "").strip(), os.environ.get("ZZ_TOKEN", "").strip()
    if env_url:
        cfg["api_url"] = env_url.rstrip("/")
    if env_token:
        cfg["token"] = env_token
    interactive = sys.stdin.isatty()
    if not cfg.get("api_url"):
        url = (input(f"Sunucu (API) adresi [{DEFAULT_API}]: ").strip() if interactive else "") or DEFAULT_API
        cfg["api_url"] = url.rstrip("/")
        changed = True
    while not TOKEN_RE.match(cfg.get("token", "")):
        if not interactive:
            sys.exit("Geçerli bot token'ı yok: config.json'a yaz ya da ZZ_TOKEN ortam değişkenini ayarla.")
        cfg["token"] = input("Bot token'ı (zzb_…, Kullanıcı ayarları → Botlar): ").strip()
        changed = True
    if changed:
        CONFIG.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        try:
            CONFIG.chmod(0o600)  # token içerir (Windows'ta etkisiz)
        except OSError:
            pass
        print(f"Ayarlar kaydedildi: {CONFIG}")
    return cfg


def parse_code(raw: str) -> str:
    """Davet linki yapıştırıldıysa sondaki kodu al."""
    raw = raw.strip()
    if "/" in raw:
        raw = [p for p in re.split(r"[/?#=]", raw) if p][-1]
    return raw


# ---------------------------------------------------------------- bot
class MusicBot:
    def __init__(self, client: ZirZirClient, spotify: search.Spotify | None = None):
        self.client = client
        self.spotify = spotify
        # (channelId, userId) -> (arama sonuçları, son seçim anı)
        self.pending: dict[tuple[str, str], tuple[list[search.Result], float]] = {}
        self.players: dict[str, SessionPlayer] = {}
        self.announce_channel: dict[str, str] = {}
        self.names: dict[str, dict[str, str]] = {}  # sessionId -> userId -> görünen ad
        # sessionId -> channelId -> ses kanalındaki kullanıcı id'leri (voice:state olaylarından)
        self.voice_states: dict[str, dict[str, set[str]]] = {}
        client.on("ready", self.on_ready)
        client.on("session_update", self.on_session_update)
        client.on("session_remove", self.on_session_remove)
        client.on("message", self.on_message)
        client.on("voice_state", self.on_voice_state)

    # -- olaylar
    async def on_ready(self, p):
        print(f"\n✅ Bağlandı: {p['user']['displayName']}")
        if not p["sessions"]:
            print("   Henüz onaylı bir oturum yok. Onay gelince otomatik başlayacak.")
        for s in p["sessions"]:
            self._print_session(s)

    async def on_session_update(self, s):
        print("🔄 Oturum güncellendi:")
        self._print_session(s)

    def _print_session(self, s):
        missing = [x for x in NEEDED_SCOPES if x not in s["scopes"]]
        voice = [c["name"] for c in s["channels"] if c["type"] == "VOICE"]
        print(f"   • {s['name']}  (ses kanalları: {', '.join(voice) or '-'})")
        if missing:
            print(f"     ⚠️ Eksik izinler: {', '.join(missing)} — oturum ayarları → Botlar'dan verilmeli.")

    async def on_session_remove(self, p):
        sp = self.players.pop(p["sessionId"], None)
        if sp:
            await sp.stop()

    async def on_voice_state(self, p):
        chans = self.voice_states.setdefault(p["sessionId"], {})
        chans[p["channelId"]] = set(p["participants"])
        sp = self.players.get(p["sessionId"])
        me = self.client.user["id"] if self.client.user else None
        # Bulunduğum kanalda benden başka kimse kalmadıysa dur ve çık.
        if sp and sp.voice and not sp.voice.closed and sp.voice.channel_id == p["channelId"]:
            if not (set(p["participants"]) - {me}):
                await sp.stop(announce_text="👋 Ses kanalında kimse kalmadı, müziği durdurdum.")

    async def on_message(self, m):
        """Komut mesajları ve arama seçimleri (messages.read izni gerekir)."""
        me = self.client.user["id"] if self.client.user else None
        content = (m.get("content") or "").strip()
        if m.get("authorId") in (None, me):
            return
        match = COMMAND_RE.match(content)
        key = (m.get("channelId"), m.get("authorId"))
        picking = not match and key in self.pending and re.fullmatch(r"\d{1,2}", content)
        if picking and time.monotonic() > self.pending[key][1]:
            del self.pending[key]
            return
        if not (match or picking):
            return
        session = self.client.session_of(m["channelId"])
        if not session:
            return
        if match:
            name = ALIASES.get(match.group(1).lower(), match.group(1).lower())
            arg = (match.group(2) or "").strip()
        else:
            name, arg = "pick", content
        user = {"id": m["authorId"], "displayName": await self.display_name(session["sessionId"], m["authorId"])}

        async def reply(text: str):
            try:
                await self.client.send(m["channelId"], text, reply_to=m["id"])
            except ApiError as e:
                log.warning("Kanala yazılamadı (%s): %s", e.code, text)

        try:
            await self.handle(session["sessionId"], m["channelId"], user, name, arg, reply)
        except UserError as e:
            await reply(f"⚠️ {e}")
        except ApiError as e:
            log.warning("API hatası (%s): %s", e.code, e)
            await reply(f"⚠️ {e}")
        except Exception as e:
            log.exception("Komut hatası")
            await reply(f"⚠️ Bir şeyler ters gitti: {e}")

    async def display_name(self, session_id: str, user_id: str) -> str:
        """Üye listesinden görünen ad (members.read izni varsa); yoksa 'biri'."""
        names = self.names.get(session_id)
        if names is None or user_id not in names:
            try:
                members = (await self.client.request("GET", f"/sessions/{session_id}/members")).get("members", [])
                names = {mb["user"]["id"]: mb.get("nickname") or mb["user"]["displayName"] for mb in members}
            except ApiError:
                names = names or {}
            self.names[session_id] = names
        return names.get(user_id, "biri")

    # -- komutlar
    async def handle(self, session_id, channel_id, user, name, arg, reply):
        self.announce_channel[session_id] = channel_id
        sp = self.player(session_id)
        if name == "play":
            if not arg:
                raise UserError(f"Kullanım: {PREFIX}play <link veya şarkı adı>")
            await self.play(session_id, user, arg, reply)
        elif name == "search":
            if not arg:
                raise UserError(f"Kullanım: {PREFIX}search <şarkı adı> (atlamak için {PREFIX}skip ya da {PREFIX}n)")
            await self.search(channel_id, user, arg, reply)
        elif name == "pick":
            await self.pick(session_id, channel_id, user, int(arg), reply)
        elif name == "help":
            await reply(HELP)
        elif name == "skip":
            cur = sp.skip()
            if not cur:
                raise UserError("Şu an çalan bir şey yok.")
            nxt = sp.queue[0] if sp.queue else (cur if sp.loop_mode == "queue" else None)
            await reply(f"⏭️ Geçildi: **{cur.title}**" + (f" — sıradaki: {nxt.label()}" if nxt else " — sırada başka şarkı yok."))
        elif name == "stop":
            if not sp.current and not sp.queue and not sp.voice:
                raise UserError("Zaten bir şey çalmıyor.")
            await sp.stop()
            await reply("⏹️ Müzik durduruldu, sıra temizlendi.")
        elif name == "queue":
            lines = []
            if sp.current:
                lines.append(f"▶️ Şimdi: {sp.current.label()}")
            lines += [f"{i}. {t.label()} — {t.requester}" for i, t in enumerate(sp.queue, 1)]
            if lines:
                total = sum(t.duration for t in [sp.current, *sp.queue] if t)
                lines.append(f"⏱️ Toplam: {fmt_time(total)} · 🔁 Loop: {LOOP_NAMES[sp.loop_mode]}")
            await reply("\n".join(lines) if lines else "Sıra boş.")
        elif name == "loop":
            mode = arg.lower()
            if not mode:
                await reply(f"🔁 Loop: {LOOP_NAMES[sp.loop_mode]}")
                return
            if mode not in LOOP_NAMES:
                raise UserError(f"Kullanım: {PREFIX}loop song|queue|off")
            sp.set_loop(mode)
            await reply(f"🔁 Loop: {LOOP_NAMES[mode]}")
        elif name == "np":
            cur = sp.current
            if not cur:
                raise UserError("Şu an çalan bir şey yok.")
            state = "⏸️ Duraklatıldı" if sp.paused else "▶️ Şimdi"
            elapsed = fmt_time(sp.elapsed) if sp.elapsed >= 1 else "0:00"
            await reply(f"{state}: **{cur.title}** [{elapsed} / {fmt_time(cur.duration)}] — isteyen: {cur.requester}")
        elif name == "pause":
            sp.pause()
            await reply(f"⏸️ Duraklatıldı. Devam için {PREFIX}resume.")
        elif name == "resume":
            sp.resume()
            await reply("▶️ Devam ediyor.")
        elif name == "remove":
            if not arg.isdecimal():
                raise UserError(f"Kullanım: {PREFIX}remove <sıra numarası>")
            await reply(f"🗑️ Sıradan silindi: {sp.remove(int(arg)).label()}")
        elif name == "shuffle":
            sp.shuffle()
            await reply("🔀 Sıra karıştırıldı.")

    async def play(self, session_id, user, query, reply):
        sp = self.player(session_id)
        if len(sp.queue) >= MAX_QUEUE:
            raise UserError(f"Sıra dolu (en fazla {MAX_QUEUE} şarkı).")
        voice_channel = await self.find_voice_channel(session_id, user["id"], sp)
        if not voice_channel:
            raise UserError(f"Önce bir ses kanalına katıl, sonra {PREFIX}play yaz.")
        log.info("%s: %splay %s", user.get("displayName"), PREFIX, query)
        track = await music.resolve(query, user.get("displayName") or "?")
        await sp.ensure_voice(voice_channel)
        pos = sp.add(track)
        if pos == 0:
            await reply(f"🎵 İndiriliyor, birazdan çalacak: {track.label()}")
        else:
            await reply(f"➕ Sıraya eklendi (#{pos}): {track.label()}")

    async def search(self, channel_id, user, term, reply):
        key = (channel_id, user["id"])
        self.pending.pop(key, None)
        results, notes = await search.search_all(term, self.spotify)
        if not results:
            raise UserError(" ".join(["Sonuç bulunamadı.", *notes]))
        self.pending[key] = (results, time.monotonic() + SELECT_SECONDS)
        lines = [f"🔎 Sonuçlar ({SELECT_SECONDS} sn içinde numara yaz):"]
        lines += [f"{i}. [{r.source}] {r.title[:80]} [{fmt_time(r.duration)}]" for i, r in enumerate(results, 1)]
        lines += [f"⚠️ {n}" for n in notes]
        await reply("\n".join(lines))

    async def pick(self, session_id, channel_id, user, number, reply):
        key = (channel_id, user["id"])
        entry = self.pending.get(key)
        if not entry:
            return
        results = entry[0]
        if not 1 <= number <= len(results):
            raise UserError(f"1-{len(results)} arası bir numara yaz.")
        del self.pending[key]  # aynı numara iki kez yazılırsa şarkı iki kez eklenmesin
        try:
            await self.play(session_id, user, results[number - 1].query, reply)
        except Exception:
            self.pending.setdefault(key, entry)  # sorunu giderip aynı numarayı tekrar yazabilsin
            raise

    def player(self, session_id: str) -> SessionPlayer:
        sp = self.players.get(session_id)
        if not sp:
            sp = SessionPlayer(self.client, session_id, lambda text, sid=session_id: self.announce(sid, text))
            self.players[session_id] = sp
        return sp

    def announce(self, session_id: str, text: str):
        ch = self.announce_channel.get(session_id)
        if not ch:
            return

        async def send():
            try:
                await self.client.send(ch, text)
            except ApiError as e:
                log.info("Kanala yazılamadı (%s): %s", e.code, text)

        asyncio.create_task(send())

    async def find_voice_channel(self, session_id: str, user_id: str, sp: SessionPlayer) -> str | None:
        """Komutu yazanın bulunduğu ses kanalı."""
        known = self.voice_states.get(session_id, {})
        for cid, people in known.items():
            if user_id in people:
                return cid
        if sp.voice and not sp.voice.closed and user_id in sp.voice.participant_ids():
            return sp.voice.channel_id
        session = self.client.sessions.get(session_id)
        if not session:
            return None
        voice = [c["id"] for c in session["channels"] if c["type"] == "VOICE"]
        if len(voice) == 1:
            return voice[0]
        # Bot açıldığından beri hareket olmayan kanalları bir anlığına yoklayıp bak.
        mine = sp.voice.channel_id if sp.voice and not sp.voice.closed else None
        for cid in voice:
            if cid in known or cid == mine:  # kendi bağlantımı düşürmemek için bulunduğum kanalı yoklama
                continue
            try:
                people = await self.probe(cid)
            except ApiError as e:
                log.info("Kanal yoklanamadı (%s): %s", e.code, e)
                continue
            known = self.voice_states.setdefault(session_id, {})
            known.setdefault(cid, set()).update(people)
            if user_id in people:
                return cid
        return None

    async def probe(self, channel_id: str) -> set[str]:
        t = await self.client.voice_token(channel_id)
        room = rtc.Room()
        try:
            await room.connect(t["url"], t["token"], rtc.RoomOptions(auto_subscribe=False))
            return {p.identity for p in room.remote_participants.values()}
        finally:
            await room.disconnect()

    async def shutdown(self):
        await asyncio.gather(*(sp.stop() for sp in self.players.values()), return_exceptions=True)


# ---------------------------------------------------------------- başlangıç
def make_spotify(cfg: dict) -> search.Spotify | None:
    # Ortam değişkenleri config.json'a göre önceliklidir.
    client_id = os.environ.get("ZZ_SPOTIFY_ID", "").strip() or cfg.get("spotify_id", "")
    secret = os.environ.get("ZZ_SPOTIFY_SECRET", "").strip() or cfg.get("spotify_secret", "")
    return search.Spotify(client_id, secret) if client_id and secret else None


async def run(cfg: dict, code: str):
    client = ZirZirClient(cfg["api_url"], cfg["token"])
    bot = MusicBot(client, make_spotify(cfg))
    music.clean_download_dir()
    try:
        if code:
            try:
                status = await client.join(code)
                if status == "pending":
                    print("⏳ Katılma isteği gönderildi. Oturumda 'Botları yönet' yetkisi olan biri onaylayınca bot çalışmaya başlar.")
                else:
                    print("✅ Oturuma katıldı.")
            except ApiError as e:
                hints = {
                    "bots_not_allowed": "Oturum ayarları → Botlar → 'Botlara izin ver' açılmalı.",
                    "owner_not_member": "Botun sahibi (sen) önce bu oturuma üye olmalı.",
                    "invalid_code": "Kod geçersiz görünüyor.",
                    "not_found": "Bu koda sahip bir oturum yok.",
                    "bots_disabled": "Sunucuda botlar kapalı.",
                    "unauthorized": "Token geçersiz. config.json'daki token'ı sil ve yeniden gir.",
                }
                print(f"❌ Katılınamadı: {e} ({e.code})")
                if e.code in hints:
                    print(f"   → {hints[e.code]}")
                if e.code in ("unauthorized", "bots_disabled"):
                    return
                print("   Daha önce katıldığın oturumlarla devam ediliyor…")

        gateway = asyncio.create_task(client.run_gateway())
        ready = asyncio.create_task(client.ready.wait())
        await asyncio.wait({gateway, ready}, return_when=asyncio.FIRST_COMPLETED)
        if not client.ready.is_set():
            ready.cancel()
            print("❌ Gateway'e bağlanılamadı.")
            return
        try:
            await client.set_commands([])  # önceki sürümün kaydettiği /play vb. komutları kaldır
        except ApiError:
            pass
        print(f"📝 Komutlar: {', '.join(PREFIX + c for c in COMMANDS)}")
        if not bot.spotify:
            print("ℹ️ Spotify ayarlı değil: arama YouTube ve SoundCloud ile çalışır (README → Spotify).")
        print(f"🎧 Hazır. Sıra limiti {MAX_QUEUE}, şarkı başına en fazla {MAX_DURATION // 60} dk. Kapatmak için Ctrl+C.\n")
        await gateway
    finally:
        await bot.shutdown()
        await client.close()
        music.clean_download_dir()


def main():
    print("=== ZirZirCord Müzik Botu ===")
    cfg = load_config()
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    if args:
        code = parse_code(args[0])
    elif os.environ.get("ZZ_INVITE_CODE"):
        code = parse_code(os.environ["ZZ_INVITE_CODE"])
    elif sys.stdin.isatty():
        code = parse_code(input("Katılınacak oturumun davet kodu (boş = önceki oturumlar): "))
    else:
        code = ""  # servis modu: daha önce katıldığı oturumlarla devam et
    try:
        asyncio.run(run(cfg, code))
    except KeyboardInterrupt:
        pass
    print("Bot kapatıldı.")


if __name__ == "__main__":
    main()
