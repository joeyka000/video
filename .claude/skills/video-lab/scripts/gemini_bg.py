"""Gemini 產生平面圖的「背景底圖」（不含文字、人物、商品）。金鑰由環境的 network secret 注入，程式不讀也不寫金鑰。
花錢規則照 CLAUDE.md：送出前先報張數與金額。先用 gemini-2.5-flash-image 試構圖（約 US$0.04／張），
定了再用 gemini-3-pro-image 出 4K（約 US$0.24／張）。做法見 references/stills.md〈五〉。
用法：gemini_bg.py <model> <prompt.txt> <out.png> [imageSize: 1K|2K|4K] [aspectRatio，預設 2:3]"""
import sys, json, base64, subprocess, tempfile, os
model, ptxt, out = sys.argv[1:4]; size = sys.argv[4] if len(sys.argv) > 4 else None
ratio = sys.argv[5] if len(sys.argv) > 5 else "2:3"
cfg = {"responseModalities": ["IMAGE"], "imageConfig": {"aspectRatio": ratio}}
if size: cfg["imageConfig"]["imageSize"] = size
body = {"contents": [{"parts": [{"text": open(ptxt, encoding='utf-8').read()}]}], "generationConfig": cfg}
bf = tempfile.NamedTemporaryFile('w', suffix='.json', delete=False); json.dump(body, bf); bf.close()
r = subprocess.run(['curl', '-s', '-X', 'POST', f'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent',
                    '-H', 'Content-Type: application/json', '--data-binary', '@' + bf.name, '--max-time', '300'], capture_output=True)
os.unlink(bf.name)
j = json.loads(r.stdout or b'{}')
if 'error' in j: print('ERROR', json.dumps(j['error'], ensure_ascii=False)[:600]); sys.exit(1)
n = 0
for c in j.get('candidates', []):
    for p in c.get('content', {}).get('parts', []):
        if 'inlineData' in p:
            open(out, 'wb').write(base64.b64decode(p['inlineData']['data'])); n += 1
        elif 'text' in p: print('TEXT:', p['text'][:300])
print('images saved:', n, '| usage:', json.dumps(j.get('usageMetadata', {})))
if not n: print(json.dumps(j)[:800]); sys.exit(2)
