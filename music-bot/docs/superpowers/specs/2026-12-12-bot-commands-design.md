# Yeni bot komutları: arama, loop, sıra yönetimi

## Amaç
Ses kanalındakilerin müziği yazı kanalından daha rahat yönetmesi: çalmadan önce seçebilmek, tekrarlatabilmek, sırayı görüp düzenleyebilmek.

## Komutlar
| Komut | Davranış |
|---|---|
| `-search <ad>`, `-s <ad>` | 10 sonuç: 4 YouTube, 3 Spotify, 3 SoundCloud (kaynak, ad, süre) |
| `-skip`, `-n` | Atlar. Eski kısaltma `-s` artık aramaya ait |
| `-loop song\|queue\|off` | Çalanı ya da tüm sırayı tekrarlar. Tek başına `-loop` durumu söyler |
| `-queue`, `-q` | Mevcut liste + toplam süre + loop durumu |
| `-np` | Çalan şarkı, geçen süre, isteyen |
| `-pause`, `-resume` | Duraklat, devam et |
| `-remove <no>` | Sıradan tek şarkı siler |
| `-shuffle` | Sırayı karıştırır |
| `-help` | Komut listesi |

## Arama kuralları
- Seçim: arayan kişi, aynı kanalda, 60 sn içinde yalnızca `1`-`10` yazar. Yeni arama eskisinin yerine geçer.
- Seçilen sonuç `-play` ile aynı yoldan geçer (ses kanalı, sıra ve süre kontrolleri).
- Spotify sonucu seçilince "sanatçı - şarkı adı" YouTube'da aranıp oradan çalınır.
- 10 dakikadan uzun sonuçlar listelenmez.
- Bir kaynak hata verirse ya da Spotify ayarlı değilse diğerleriyle devam edilir ve eksik kaynak mesajda belirtilir. Bu durumda liste 10'dan kısa olabilir.

## Loop kuralları
- `-skip` sonraki şarkıya geçer; şarkı loop'u açıksa kapatır. Sıra loop'unda atlanan şarkı sıranın sonuna gider.
- `-stop` loop'u sıfırlar.
- Tekrar çalarken "Çalıyor" mesajı yeniden atılmaz (şarkı loop'u).
- Hata veren şarkı tekrar denenmez.

## Kısıtlar
- Sıra en fazla 10, şarkı en fazla 10 dakika.
- Spotify: geliştirici uygulaması (Client ID, Client Secret) ve uygulama sahibinde Premium gerekir. Bilgiler `config.json` ya da `ZZ_SPOTIFY_ID` / `ZZ_SPOTIFY_SECRET` ile verilir; koda ve loglara yazılmaz.
- Yeni Python paketi eklenmez (Spotify için mevcut `aiohttp`, diğerleri için `yt-dlp`).

## Kapsam dışı
Spotify'dan ses çalmak, Spotify/YouTube çalma listesi aktarmak, ses seviyesi, slash komutları, yeniden başlatınca sırayı hatırlamak.

## Yaklaşımlar (arama kaynağı)
- YouTube + Spotify: Spotify kataloğu gelir, Premium ve anahtar ister.
- YouTube + Deezer: anahtarsız olması beklenir, Spotify değildir.
- YouTube + SoundCloud: kurulum istemez, amatör yükleme çoktur.

**Seçilen:** üçü birden (YouTube + Spotify + SoundCloud), kullanıcının kararı.

## Uygulayana bırakılanlar
Kod yapısı, mesaj metinleri, test düzeni (projede henüz test yok).
