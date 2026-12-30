#!/usr/bin/env python3
import fcntl, json, math, re, secrets, socket, struct, threading, time
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs
from ytmusicapi import YTMusic

ROOT = Path(__file__).parent
CONF = Path.home() / '.config/pear-remote'
CONF.mkdir(parents=True, exist_ok=True)
keyfile = CONF / 'key'
if not keyfile.exists():
    keyfile.write_text(secrets.token_urlsafe(16))
    keyfile.chmod(0o600)
KEY = keyfile.read_text().strip()
yt = YTMusic(str(CONF / 'browser.json'), language='ru')
lock = threading.Lock()

TTL = {'suggest': 300, 'search': 900, 'home': 600, 'library': 120, 'list': 600}
CACHE_MAX = 256
cache = OrderedDict()

def cached(kind, key, loader):
    ck = (kind, key)
    now = time.monotonic()
    hit = cache.get(ck)
    if hit and hit[0] > now:
        cache.move_to_end(ck)
        return hit[1]
    value = loader()
    cache[ck] = (now + TTL[kind], value)
    cache.move_to_end(ck)
    while len(cache) > CACHE_MAX:
        cache.popitem(last=False)
    return value

def sub_of(x):
    sub = ', '.join(a['name'] for a in x.get('artists') or [] if a.get('name'))
    if not sub and isinstance(x.get('album'), dict):
        sub = x['album'].get('name', '')
    if not sub and isinstance(x.get('author'), dict):
        sub = x['author'].get('name', '')
    if not sub:
        sub = str(x.get('count') or x.get('itemCount') or '')
    return sub

def item(x):
    thumbs = x.get('thumbnails') or x.get('thumbnail') or []
    bid, pid = x.get('browseId'), x.get('playlistId')
    if bid and bid.startswith('VL') and not pid:
        pid, bid = bid, None
    return {
        'title': x.get('title') or '',
        'sub': sub_of(x),
        'duration': x.get('duration') or '',
        'img': thumbs[-1]['url'] if thumbs else '',
        'videoId': x.get('videoId'),
        'playlistId': pid,
        'browseId': bid,
    }

def tokens(s):
    return set(re.findall(r'\w+', (s or '').lower()))

STOP = {'и', 'в', 'на', 'с', 'по', 'для', 'не', 'the', 'a', 'of', 'feat', 'ft'}
KIND_BONUS = {'song': 8, 'video': 3, 'album': 2, 'playlist': 1}
GROUPS = (
    ('Лучшее', 'top', 'all'),
    ('Песни', 'song', 'songs'),
    ('Видео', 'video', 'videos'),
    ('Плейлисты', 'playlist', 'playlists'),
    ('Альбомы', 'album', 'albums'),
)
FILTERS = {'songs', 'videos', 'playlists', 'albums'}

def relevance(x, query, q_tokens):
    title = x.get('title') or ''
    tl, ql = title.lower(), query.lower()
    sub = sub_of(x).lower()
    s = 120 if tl == ql else 60 if tl.startswith(ql) else 35 if ql in tl else 0
    if q_tokens:
        s += 25 * len(q_tokens & tokens(title)) / len(q_tokens)
        s += 12 * len(q_tokens & tokens(sub)) / len(q_tokens)
    if ql and ql in sub:
        s += 10
    s += KIND_BONUS.get(x.get('resultType'), 0)
    views = x.get('views')
    n = None
    if isinstance(views, (int, float)):
        n = views
    elif isinstance(views, str):
        m = re.search(r'(\d+(?:[.,]\d+)?)\s*(млн|м|mil|m|тыс|k)', views.lower())
        if m:
            val = float(m[1].replace(',', '.'))
            n = val * (1_000_000 if m[2].startswith(('млн', 'm', 'mil')) else 1_000)
    if n:
        s += min(12, 4 * math.log10(1 + n / 1_000_000))
    if x.get('isAvailable') is False:
        s -= 40
    # Не занижать каверы и тексты, если пользователь сам их ищет
    if not (q_tokens & tokens('lyrics cover karaoke караоке кавер текст')):
        if re.search(r'(lyrics|lyrical|караоке|karaoke|текст песни)', tl):
            s -= 12
    return s

def search_data(query, filt):
    found = cached('search', query.lower(), lambda: yt.search(query, limit=50))
    q_tokens = tokens(query) - STOP or tokens(query)
    chosen = [(t, k) for t, k, f in GROUPS if k != 'top' and (filt == 'all' or f == filt)]
    by_kind = {k: [] for _, k in chosen}
    seen = set()
    for idx, x in enumerate(found):
        kind = x.get('resultType')
        if kind not in by_kind:
            continue
        if kind == 'album' and not (
            str(x.get('browseId') or '').startswith('MPRE')
            or str(x.get('playlistId') or '').startswith('OLAK')
        ):
            continue
        ident = x.get('videoId') or x.get('playlistId') or x.get('browseId')
        if not ident or ident in seen:
            continue
        seen.add(ident)
        by_kind[kind].append((-relevance(x, query, q_tokens), idx, item(x)))
    out = []
    if filt == 'all':
        top = sorted((r for rows in by_kind.values() for r in rows), key=lambda r: (r[0], r[1]))[:3]
        if len(top) > 1:
            out.append({'title': 'Лучшее', 'items': [r[2] for r in top]})
    for title, kind in chosen:
        if by_kind[kind]:
            out.append({'title': title, 'items': [r[2] for r in sorted(by_kind[kind], key=lambda r: (r[0], r[1]))[:20]]})
    return out

def data(path, q):
    if path == '/ytm/home':
        return cached('home', '', lambda: [
            {'title': s['title'], 'items': [item(x) for x in s['contents'] if x]}
            for s in yt.get_home(limit=6)
        ])
    if path == '/ytm/suggest':
        text = q.get('q', [''])[0].strip()
        if not text:
            return []
        return cached('suggest', text.lower(), lambda: yt.get_search_suggestions(text)[:8])
    if path == '/ytm/search':
        text = q.get('q', [''])[0].strip()
        if not text:
            return []
        filt = q.get('filter', ['all'])[0]
        if filt not in FILTERS:
            filt = 'all'
        return search_data(text, filt)
    if path == '/ytm/library':
        return cached('library', '', lambda: [item(x) for x in yt.get_library_playlists(limit=50)])
    if path == '/ytm/list':
        i = q['id'][0]
        return cached('list', i, lambda: [
            item(x) for x in (
                yt.get_album(i) if i.startswith('MPRE') else yt.get_playlist(i, limit=100)
            )['tracks'] if x.get('videoId')
        ])

class H(BaseHTTPRequestHandler):
    def send(self, code, body, kind='application/json'):
        self.send_response(code)
        self.send_header('Content-Type', kind + '; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == '/':
            return self.send(200, (ROOT / 'index.html').read_bytes(), 'text/html')
        if not secrets.compare_digest(self.headers.get('X-Key', '').encode(), KEY.encode()):
            return self.send(403, b'{}')
        try:
            with lock:
                result = data(u.path, parse_qs(u.query))
            if result is None:
                return self.send(404, b'{}')
            self.send(200, json.dumps(result).encode())
        except Exception as e:
            print(repr(e))
            self.send(502, b'{}')

def lan_ip():
    skip = ('lo', 'tailscale', 'singbox', 'tun', 'wg', 'docker', 'veth', 'ppp', 'sit')
    for _, name in socket.if_nameindex():
        if name.startswith(skip):
            continue
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                raw = fcntl.ioctl(s.fileno(), 0x8915, struct.pack('256s', name[:15].encode()))
                ip = socket.inet_ntoa(raw[20:24])
        except OSError:
            continue
        if ip.startswith(('192.168.', '10.')) or ip.startswith(tuple(f'172.{n}.' for n in range(16, 32))):
            return ip
    return '127.0.0.1'

print(f'Адрес для телефона: http://{lan_ip()}:8787/#{KEY}', flush=True)
ThreadingHTTPServer(('0.0.0.0', 8787), H).serve_forever()
