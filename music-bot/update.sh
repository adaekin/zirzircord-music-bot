#!/usr/bin/env bash
# yt-dlp sık bozulur (YouTube değişiklikleri); güncelle ve botu yeniden başlat.
cd "$(dirname "$0")" || exit 1
venv/bin/python -m pip install -U yt-dlp
systemctl is-active --quiet zirzircord-bot && sudo systemctl restart zirzircord-bot
venv/bin/python -m pip show yt-dlp | grep -i '^version'
