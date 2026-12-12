# Yeni Bot Komutları Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox syntax.

**Goal:** Arama, loop, pause, sıra yönetimi ve yardım komutları.
**Architecture:** Arama yeni `search.py` modülünde; çalma durumu (loop, pause, geçen süre) `music.SessionPlayer` içinde; komut ayrıştırma ve seçim `main.MusicBot` içinde.
**Tech Stack:** Python 3.11+, yt-dlp, aiohttp, unittest (yeni paket yok).
**Spec:** docs/superpowers/specs/2026-12-12-bot-commands-design.md

## Global Constraints
- Sıra en fazla 10, şarkı en fazla 10 dakika. Yeni paket yok.
- Spotify bilgileri `config.json` (`spotify_id`, `spotify_secret`) ya da `ZZ_SPOTIFY_ID` / `ZZ_SPOTIFY_SECRET`; loglanmaz.
- Commit yok (kullanıcı istemedi).

## Review Focus
- Loop açıkken `-stop`: hiçbir şarkı sıraya geri dönmemeli, mp3 kalmamalı.
- Çözülemeyen/boş ses dosyası + şarkı loop'u: sonsuz döngü olmamalı.
- Duraklatılmışken `-skip` / `-stop`: takılmamalı.
- Arama sonucu yokken ya da süresi geçmişken sayı yazmak: sessizce yok sayılmalı.
- Seçim sırasında "ses kanalında değilsin" hatası: aynı sayı tekrar yazılabilmeli.

### Task 1: search.py
**Files:** Create `search.py`; Test `tests/test_search.py`
**Produces:** `Result(source, title, duration, query)`; `Spotify(client_id, secret).search(term, n) -> list[Result]`; `async search_all(term, spotify) -> tuple[list[Result], list[str]]`
- [ ] Testler: kota 4/3/3; uzun ve süresiz sonuçlar elenir; Spotify yoksa / kaynak hata verirse not döner.
- [ ] Fail gör, uygula, pass gör.

### Task 2: SessionPlayer
**Files:** Modify `music.py`; Test `tests/test_player.py`
**Produces:** `loop_mode: str`, `set_loop(mode)`, `paused: bool`, `pause()`, `resume()`, `elapsed: float`, `remove(n) -> Track`, `shuffle()`
- [ ] Testler: şarkı loop'u tekrarlar ve dosyayı tutar; "Çalıyor" bir kez; skip loop'u kapatır; sıra loop'u sona ekler; stop sıfırlar; hatalı şarkı tekrarlanmaz; pause çerçeve göndermez; remove/shuffle.
- [ ] Fail gör, uygula, pass gör.

### Task 3: komutlar, ayar, README
**Files:** Modify `main.py`, `README.md`; Test `tests/test_commands.py`
**Consumes:** Task 1 ve 2.
- [ ] Testler: `-s` arama, `-n` atlama; sayı ile seçim (yalnızca aynı kişi/kanal, 60 sn); hata sonrası tekrar seçim; `-help`, `-loop`, `-queue` metni.
- [ ] Fail gör, uygula, pass gör. README komut tablosu ve Spotify kurulumu.
