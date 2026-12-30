# Pear remote — контекст для продолжения разработки

Веб-пульт (PWA) для **Pear Desktop** на Android в стиле YouTube Music: главная с рекомендациями,
библиотека плейлистов, поиск, мини-плеер, полноэкранный плеер, очередь, повтор трека.
Звук играет на ПК в Pear Desktop, телефон только управляет.

## Файлы комплекта

- `index.html` — весь фронтенд (HTML/CSS/JS без сборки), одна страница.
- `server.py` — локальный HTTP-сервер на Python (порт `8787`), отдаёт страницу и данные YouTube Music.
- `auth.py` — повторный вход в Google: читает «Copy as cURL» из буфера (`wl-paste`) и пишет `browser.json`.
- `pear-remote.service` — пользовательский systemd-юнит автозапуска.

**Не включены намеренно:** `~/.config/pear-remote/browser.json` (cookies Google, доступ к аккаунту)
и `~/.config/pear-remote/key` (ключ доступа к серверу). Их нельзя отправлять в чаты или публиковать.

## Архитектура

```
Android (Chrome, PWA) ──http://192.168.31.21:8787/#KEY──┐
                                                        ▼
                                      server.py (0.0.0.0:8787, X-Key)
                                        ├─► ytmusicapi ─► YouTube Music (browser.json)
                                        └─► index.html
Android ──http://<ПК>:26538──► Pear Desktop API Server (плагин API Server)
```

- Pear Desktop установлен из AUR (`pear-desktop`), плагин **API Server** включён, слушает `0.0.0.0:26538`.
  Авторизация: `POST /auth/phone` → `accessToken`, дальше `Authorization: Bearer <token>` для `/api/v1/*`.
  Используемые маршруты: `song`, `queue` (GET/POST/PATCH/DELETE), `toggle-play`, `next`, `previous`,
  `play`, `seek-to`, `volume` (GET/POST), `like-state`, `like`, `shuffle`, `repeat-mode`, `switch-repeat`.
  Спецификация доступна на ПК по `http://127.0.0.1:26538/doc`.
- `server.py` использует `ytmusicapi` 1.12.5 (`YTMusic(browser.json, language='ru')`),
  встроенный кэш `OrderedDict` (TTL/LRU 256) и потокобезопасный доступ через `threading.Lock`.
- Ключ из `~/.config/pear-remote/key` (права 600) телефон получает в фрагменте адреса `#...` и
  сохраняет в `localStorage`, затем шлёт в заголовке `X-Key`. При несовпадении — `403`.
- `pear-remote.service`: `ExecStart=/usr/bin/python3 %h/pear-remote/server.py`
  (системный Python с `python-ytmusicapi`; `venv` в папке проекта необязателен).

## Маршруты `server.py`

| Путь | Параметры | Что возвращает |
|---|---|---|
| `/` | — | `index.html` |
| `/ytm/home` | — | секции рекомендаций `[{title, items}]` |
| `/ytm/suggest` | `q` | до 8 подсказок (строки) |
| `/ytm/search` | `q`, `filter=all\|songs\|videos\|playlists\|albums` | секции «Лучшее», «Песни», «Видео», «Плейлисты», «Альбомы» |
| `/ytm/library` | — | плейлисты пользователя |
| `/ytm/list` | `id` | треки плейлиста/альбома |

Все `/ytm/*` требуют `X-Key`, отдают `Cache-Control: no-store`; ошибки → `502`, неверный ключ → `403`.

## Важные особенности (чтобы не сломать)

1. В `ytmusicapi` 1.12.5 вызовы `yt.search(q, filter='songs')` и `filter='videos'`
   **возвращают пустой список**. Поэтому используется общий `yt.search(q, limit=50)`,
   затем группировка по `resultType` (`song`, `video`, `playlist`, `album`), фильтрация и
   ранжирование на сервере (совпадение фразы, покрытие токенов в названии/исполнителе,
   приоритет песен, логарифмический бонус за просмотры incl. «886 млн», штраф за lyrics/караоке).
2. Форматы идентификаторов из поиска: `browseId` плейлистов начинается с `VL` → переписывается
   в `playlistId` (для `get_playlist`); альбомы с `MPRE...` идут в `get_album`, `OLAK...` — в `get_playlist`.
   Пустые/битые карточки исполнителей (`UC...` без названия) отфильтрованы.
3. В `index.html` подсказки (`#suggest`) и результаты (`#results`) разделены, поиск использует
   собственный счётчик `searchSeq` + `AbortController` + debounce 250 мс (общий `view` используется
   только для вкладок «Главная»/«Библиотека»). История до 15 запросов хранится в `localStorage`
   под ключом `pear-history`, удаляется по кнопке `×`.
4. Ползунки (`#seek`, `#vol`) используют `drag`/`hold` и локальную интерполяцию позиции,
   чтобы обновление раз в 2 с не дёргало их; громкость отправляется очередно без залипания.
5. `play(tracks, single)`: один трек вставляется `INSERT_AFTER_CURRENT_VIDEO` + `next`;
   плейлист очищает очередь, добавляет до 50 треков с паузой 150 мс, ставит `index: 0` и `play`.

## Окружение и команды

CachyOS (Arch), оболочка **fish**, IPv4 ПК `192.168.31.21` (eno1) / `192.168.31.69` (wlan0),
телефон `192.168.31.67`; Tailscale и sing-box подняты, но для LAN не используются.
`ufw` разрешает `26538` и `8787` из `192.168.0.0/16`.

```fish
# статус и лог (маскировка ключа)
systemctl --user status pear-remote
journalctl --user -u pear-remote -n 30 --no-pager | string replace -r '#\S+' '#***'

# после замены файлов
systemctl --user restart pear-remote

# QR-код для телефона с текущим ключом
qrencode -t ansiutf8 "http://192.168.31.21:8787/#"(cat ~/.config/pear-remote/key)

# обновление cookies Google (при истечении)
~/pear-remote/venv/bin/python ~/pear-remote/auth.py
# браузер: приватное окно → music.youtube.com → F12 → Network → запрос browse →
# правой кнопкой → Copy as cURL → вернуться в терминал и Enter
```

При первом подключении телефона Pear Desktop показывает запрос доступа — нужно разрешить.
При смене ключа старый ярлык на телефоне даёт `403`: удалить ярлык/вкладку и открыть новую QR-ссылку.
