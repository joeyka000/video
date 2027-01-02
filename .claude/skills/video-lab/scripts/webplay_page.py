"""把 webplay_build.py 的輸出組成可發佈的私人播放頁資料夾（index.html、pack.json、cover.jpg）。

用法：python webplay_page.py <webplay_build 的輸出資料夾> <頁面資料夾> --title 片名 --cover 封面圖 --filename 下載檔名.mp4
        [--number 2026] [--chapters chapters.json] [--blob 對照.json] [--local] [--template 範本.html]
  --number    片名後面用數字字體排的一段（年份、集數），沒有就不排
  --chapters  [{"t": 秒, "name": "章節名"}, …]；沒給就只有一個「開始」
  --blob      {"p00.mp4": "/_blob/<id>", …}：各段上傳到頁面素材庫後的位址（Artifact 上傳結果）
  --local     把各段影片也放進頁面資料夾（本機檢查用；總量 ≤ 256 MB 時也可以直接跟頁面一起發佈）
流程、上限與踩過的坑見 references/webplay.md。"""
import html
import json
import os
import shutil
import sys

build, site = sys.argv[1], sys.argv[2]


def opt(name, default=None):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


here = os.path.dirname(os.path.abspath(__file__))
tpl = opt('--template', os.path.join(os.path.dirname(here), 'templates', 'web_player.html'))
title, number, cover = opt('--title'), opt('--number'), opt('--cover')
assert title and cover, '要給 --title 和 --cover'
man = json.load(open(os.path.join(build, 'manifest.json')))
man['filename'] = opt('--filename', 'film.mp4')
man['chapters'] = json.load(open(opt('--chapters'))) if '--chapters' in sys.argv else [dict(t=0.0, name='開始')]
if '--blob' in sys.argv:
    ids = json.load(open(opt('--blob')))
    for p in man['parts']:
        p['u'] = ids[p['u']]

if os.path.isdir(site):
    shutil.rmtree(site)
os.makedirs(site)
page = open(tpl, encoding='utf-8').read()
mins, secs = divmod(int(man['dur'] + 0.5), 60)
fps = man['fps'].split('/')
fps = round(int(fps[0]) / int(fps[1] if len(fps) > 1 else 1))
search = (f"A private player page for a short film, about {mins} minutes {secs} seconds at {man['h']}p {fps}fps. Press play to stream the whole film "
          "in the page, jump between its chapters, or prepare and save it as one MP4 file. Dark warm background, ivory serif type, thin gold lines.")
h1 = html.escape(title) + (f' <span class="num">{html.escape(number)}</span>' if number else '')
fill = {'__TITLE__': html.escape(title + (' ' + number if number else '')), '__SEARCH__': search, '__H1__': h1,
        '__MANIFEST__': json.dumps(man, ensure_ascii=False, separators=(',', ':')).replace('<', '\\u003c')}
for k, v in fill.items():
    assert page.count(k) == 1, k
    page = page.replace(k, v)
open(os.path.join(site, 'index.html'), 'w', encoding='utf-8').write(page)
shutil.copy(os.path.join(build, 'pack.json'), os.path.join(site, 'pack.json'))
shutil.copy(cover, os.path.join(site, 'cover.jpg'))
if '--local' in sys.argv:
    for p in man['parts']:
        shutil.copy(os.path.join(build, p['u']), os.path.join(site, p['u']))
print(site, len(os.listdir(site)), '個檔；', len(man['parts']), '段；章節', len(man['chapters']))
