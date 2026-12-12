#!/usr/bin/env bash
# Linux kurulumu: venv + paketler. `./kur.sh --service` ayrıca systemd servisini kurar ve başlatır (sudo ister).
set -euo pipefail
cd "$(dirname "$0")"
DIR="$(pwd)"

command -v python3 >/dev/null || { echo "python3 yok. Kur: sudo apt install -y python3 python3-venv python3-pip"; exit 1; }
python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' || { echo "Python 3.10+ gerekli."; exit 1; }
[ -x venv/bin/python ] || python3 -m venv venv || { echo "python3-venv eksik: sudo apt install -y python3-venv"; exit 1; }
venv/bin/python -m pip install --upgrade pip
venv/bin/python -m pip install -r requirements.txt
chmod +x baslat.sh update.sh

if [ "${1:-}" = "--service" ]; then
  [ -f config.json ] || { echo "Önce ./baslat.sh ile bir kez çalıştırıp token'ı ve davet kodunu gir (config.json oluşsun), sonra Ctrl+C yapıp bunu tekrar çalıştır."; exit 1; }
  RUN_USER="${SUDO_USER:-$(id -un)}"
  sed -e "s|@USER@|$RUN_USER|g" -e "s|@DIR@|$DIR|g" zirzircord-bot.service | sudo tee /etc/systemd/system/zirzircord-bot.service >/dev/null
  sudo systemctl daemon-reload
  sudo systemctl enable --now zirzircord-bot
  echo "Servis çalışıyor. Log: journalctl -u zirzircord-bot -f"
else
  echo "Kurulum tamam. Elle: ./baslat.sh   |   7/24 servis: ./kur.sh --service"
fi
