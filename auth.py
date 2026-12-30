#!/usr/bin/env python3
import re, subprocess, sys
from pathlib import Path
import ytmusicapi

input('Скопируйте запрос как cURL, затем нажмите здесь Enter: ')
curl = subprocess.run(['wl-paste', '--no-newline'], capture_output=True, text=True).stdout
headers = re.findall(r"(?:-H|--header) \$?'([^']*)'", curl)
cookie = re.search(r"(?:-b|--cookie) \$?'([^']*)'", curl)
if cookie:
    headers.append('cookie: ' + cookie[1])
names = {h.split(':', 1)[0].lower() for h in headers}
missing = {'cookie', 'x-goog-authuser'} - names
if missing:
    subprocess.run(['wl-copy', '--clear'])
    sys.exit('Не хватает: ' + ', '.join(missing) + '. Нужен Copy as cURL для запроса browse.')

path = Path.home() / '.config/pear-remote/browser.json'
path.parent.mkdir(parents=True, exist_ok=True)
path.touch(mode=0o600, exist_ok=True)
path.chmod(0o600)
ytmusicapi.setup(filepath=str(path), headers_raw='\n'.join(headers))
subprocess.run(['wl-copy', '--clear'])
print('Готово:', path)
