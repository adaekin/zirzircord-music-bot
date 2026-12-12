# ZirZirCord Müzik Botu

Bir ZirZirCord oturumuna davet koduyla katılır, ses kanalına girer ve YouTube (ve yt-dlp'nin
desteklediği diğer siteler) şarkılarını mp3 olarak indirip çalar. Python ile yazıldı; tüm paketler
(yt-dlp ve ffmpeg dahil) bu klasördeki `venv` içine kurulur, sistemine global bir şey kurulmaz.

## Komutlar (oturumdaki herhangi bir yazı kanalına normal mesaj olarak)

| Komut | Kısa | Ne yapar |
|---|---|---|
| `-play <link veya şarkı adı>` | `-p` | Şarkıyı bulur, mp3 olarak indirir ve çalar. Bir şarkı çalarken yazılırsa sıraya ekler. |
| `-skip` | `-s` | Sıradaki şarkıya geçer (sıra boşsa müzik durur). |
| `-stop` | | Müziği durdurur, sırayı temizler, ses kanalından çıkar. |
| `-queue` | `-q` | Çalan şarkıyı ve sırayı gösterir. |

- Sırada en fazla **10** şarkı bekleyebilir (çalan hariç).
- **10 dakikadan** uzun şarkılar ve canlı yayınlar reddedilir.
- Her şarkının mp3'ü bitince, geçilince ya da `-stop` ile hemen silinir (`downloads/` klasörü).
- Bot, `-play` yazan kişinin bulunduğu ses kanalına girer. Kanalda kimse kalmazsa durur;
  sıra bittikten 2 dakika sonra kanaldan çıkar.
- Bot cevaplarını komut mesajına yanıt olarak yazar.

## Kurulum

1. **Bot hesabı oluştur:** ZirZirCord'da *Kullanıcı ayarları → Botlar* → yeni bot. İstenen izinler:
   `messages.read` (komut mesajlarını görmek için), `messages.write`, `voice.connect`, `voice.speak`
   (isteğe bağlı: `members.read`, cevaplarda isteyenin adını yazabilmek için).
   Bot daha önce bu izinler olmadan oluşturulduysa, botun ayarlarından izinleri güncelle.
   Token'ı kopyala (`zzb_…`, yalnızca bir kez gösterilir).
2. **Oturumda botlara izin ver:** *Oturum ayarları → Botlar → Botlara izin ver* açık olmalı
   (kapalıysa bot `This session does not allow bots` hatası alır; bu ayarı oturumun sahibi ya da
   yöneticisi açabilir). Botun sahibi (sen) o oturumun üyesi olmalısın.
3. **Paketleri kur:** `kur.bat`'a çift tıkla (venv oluşturur ve `requirements.txt`'i içine kurar).
   Elle yapmak istersen:
   ```powershell
   python -m venv venv
   ```
   ```powershell
   venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

## Linux sunucuda 7/24 çalıştırma (systemd)

Debian/Ubuntu örneği. Bot çökerse ya da sunucu yeniden başlarsa systemd otomatik başlatır.

1. Gerekenleri kur: `sudo apt update && sudo apt install -y python3 python3-venv python3-pip git`
2. Projeyi sunucuya al (`git clone <repo>` ya da `scp`) ve `music-bot` klasörüne gir.
3. Paketleri kur: `./kur.sh` (ffmpeg `imageio-ffmpeg` ile venv'e gelir, ayrıca kurmana gerek yok).
4. **Bir kez elle çalıştır:** `./baslat.sh` → token'ı ve davet kodunu gir, "✅ Bağlandı" görünce `Ctrl+C`.
   Token `config.json`'a (izin 600) kaydedilir; oturum sunucuda kayıtlı kaldığı için servis davet kodu istemez.
5. Servisi kur ve başlat: `./kur.sh --service`
6. Kontrol: `systemctl status zirzircord-bot` · canlı log: `journalctl -u zirzircord-bot -f`

Günlük işler: yeniden başlat `sudo systemctl restart zirzircord-bot`, durdur `sudo systemctl stop zirzircord-bot`.
YouTube değişince yt-dlp bozulabilir: `./update.sh` (yt-dlp'yi günceller ve botu yeniden başlatır).
Token'ı dosya yerine ortam değişkeniyle vermek istersen servis dosyasına `Environment=ZZ_TOKEN=...`
(ve `ZZ_API_URL`, `ZZ_INVITE_CODE`) ekleyebilirsin; etkileşimsiz modda eksik token varsa bot hata verip çıkar.

## Çalıştırma

`baslat.bat`'a çift tıkla (ya da `venv\Scripts\python.exe main.py`).

- İlk açılışta sunucu adresini (varsayılan `https://api.yagizylldrm.dev`) ve bot token'ını sorar,
  `config.json`'a kaydeder. Token'ı değiştirmek için `config.json`'ı sil.
- Her açılışta **hangi oturumun davet koduna** katılacağını sorar (davet linki de yapıştırılabilir).
  Boş bırakırsan daha önce katıldığı oturumlarla devam eder.
  Kodu doğrudan da verebilirsin: `baslat.bat ABCD1234`
- Oturumda *Onay gerekli* açıksa bot `PENDING` bekler; *Botları yönet* yetkisi olan biri
  oturum ayarlarından onaylayıp izinleri verince bot kendiliğinden çalışmaya başlar.
- Kapatmak için konsolda `Ctrl+C`.

## Bilinmesi gerekenler

- Sunucu kuralı gereği bot, oturumda en az bir kişi varken ses kanalına girebilir.
- Bot açıldığında birden fazla ses kanalı varsa ve senin hangisinde olduğunu henüz bilmiyorsa,
  kanallara bir anlığına girip seni arar (o kanallarda botu kısa süre görebilirsiniz).
- `config.json` bot token'ını içerir; kimseyle paylaşma.

## Dosyalar

| Dosya | İçerik |
|---|---|
| `main.py` | Başlangıç (token / davet kodu), `-` komutları, ses kanalı bulma |
| `music.py` | yt-dlp ile arama/indirme, ffmpeg ile çözme, kuyruk ve çalma |
| `zirzir.py` | ZirZirCord bot API istemcisi: REST, gateway (Socket.IO), LiveKit ses |
