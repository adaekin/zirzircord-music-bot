#!/usr/bin/env bash
# Elle başlatma (ilk kurulumda token / davet kodu girmek için). Servis: zirzircord-bot.service
cd "$(dirname "$0")" || exit 1
[ -x venv/bin/python ] || { echo "venv yok, önce ./kur.sh çalıştır."; exit 1; }
exec venv/bin/python main.py "$@"
