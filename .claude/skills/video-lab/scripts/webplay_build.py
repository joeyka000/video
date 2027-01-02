"""把一支「分片 MP4」（fMP4）切成網頁播放用的分段，並算出「一般 MP4」的組裝配方。

用法：python webplay_build.py <stream.mp4（fMP4）> <輸出資料夾> [--max-mib 16] [--ramp]

stream.mp4 的做法（H.264＋AAC、每 2 秒一個關鍵格、分片 MP4）：
  ffmpeg -i 母帶.mp4 -c:v libx264 -preset slow -b:v 18000k -maxrate 27000k -bufsize 54000k -profile:v high -level 4.2 \
         -pix_fmt yuv420p -g 120 -c:a copy -movflags +frag_keyframe+empty_moov+default_base_moof stream.mp4
完整流程與上限見 references/webplay.md。

輸出：
  pNN.mp4      每段 = 初始化段（ftyp+moov）＋連續幾個分片；每段本身就是一支可播的 MP4
  pack.json    {head, recipe}（base64）：head =「一般 MP4」裡不是影音資料的位元組（ftyp、moov、mdat 表頭）；
               recipe = Uint32 三元組 (來源, 位移, 長度)，來源 = 段落編號，0xFFFFFFFF = head
  manifest.json  給頁面用的索引（總長、編碼字串、每段起訖秒與大小、一般 MP4 的大小與 sha256）

驗證：用 recipe 從各段＋head.bin 重組，sha256 必須和 ffmpeg 直接轉出的一般 MP4（faststart）完全相同。"""
import hashlib
import json
import os
import struct
import subprocess
import sys

src, out = sys.argv[1], sys.argv[2]
MAX = int(float(sys.argv[sys.argv.index('--max-mib') + 1]) * 1024 * 1024) if '--max-mib' in sys.argv else 30 * 1024 * 1024
os.makedirs(out, exist_ok=True)


def boxes(f, start, end):
    """列出 [start, end) 裡同一層的 box：(type, offset, size, header_size)。"""
    res, p = [], start
    while p < end:
        f.seek(p)
        h = f.read(16)
        size, typ = struct.unpack('>I4s', h[:8])
        hs = 8
        if size == 1:
            size = struct.unpack('>Q', h[8:16])[0]
            hs = 16
        elif size == 0:
            size = end - p
        res.append((typ.decode('latin1'), p, size, hs))
        p += size
    return res


def probe(path):
    """每條串流的封包 (pos, size)，依檔案內順序。"""
    txt = subprocess.check_output(['ffprobe', '-v', 'error', '-show_entries', 'packet=stream_index,pos,size', '-of', 'csv=p=0', path]).decode()
    per = {}
    for line in txt.splitlines():
        a = line.split(',')
        if len(a) < 3 or not a[1] or not a[2]:
            continue
        s, size, pos = int(a[0]), int(a[1]), int(a[2])
        per.setdefault(s, []).append((pos, size))
    return per


def info(path):
    j = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-show_streams', '-show_format', '-of', 'json', path]))
    v = next(s for s in j['streams'] if s['codec_type'] == 'video')
    a = next(s for s in j['streams'] if s['codec_type'] == 'audio')
    return j, v, a


# ── 1. 分片 MP4 的結構 ──
total = os.path.getsize(src)
with open(src, 'rb') as f:
    top = boxes(f, 0, total)
    first_moof = next(o for t, o, s, h in top if t == 'moof')
    init = (0, first_moof)
    moov = next((o, s, h) for t, o, s, h in top if t == 'moov')
    # 影像軌的 track_ID 與 timescale
    vid_id = vid_ts = None
    for t, o, s, h in boxes(f, moov[0] + moov[2], moov[0] + moov[1]):
        if t != 'trak':
            continue
        tid = ts = hdlr = None
        for t2, o2, s2, h2 in boxes(f, o + h, o + s):
            if t2 == 'tkhd':
                f.seek(o2 + h2)
                d = f.read(32)
                tid = struct.unpack('>I', d[20:24] if d[0] == 1 else d[12:16])[0]
            if t2 == 'mdia':
                for t3, o3, s3, h3 in boxes(f, o2 + h2, o2 + s2):
                    if t3 == 'mdhd':
                        f.seek(o3 + h3)
                        d = f.read(32)
                        ts = struct.unpack('>I', d[20:24] if d[0] == 1 else d[12:16])[0]
                    if t3 == 'hdlr':
                        f.seek(o3 + h3 + 8)
                        hdlr = f.read(4)
        if hdlr == b'vide':
            vid_id, vid_ts = tid, ts
    assert vid_id and vid_ts, '找不到影像軌'
    frags = []                                   # (offset, size, t0 秒)
    i = 0
    while i < len(top):
        t, o, s, h = top[i]
        if t == 'moof':
            assert top[i + 1][0] == 'mdat', top[i + 1]
            t0 = None
            for t2, o2, s2, h2 in boxes(f, o + h, o + s):
                if t2 != 'traf':
                    continue
                tid = tf = None
                for t3, o3, s3, h3 in boxes(f, o2 + h2, o2 + s2):
                    f.seek(o3 + h3)
                    d = f.read(24)
                    if t3 == 'tfhd':
                        tid = struct.unpack('>I', d[4:8])[0]
                    if t3 == 'tfdt':
                        tf = struct.unpack('>Q', d[4:12])[0] if d[0] == 1 else struct.unpack('>I', d[4:8])[0]
                if tid == vid_id:
                    t0 = tf / vid_ts
            assert t0 is not None, '分片裡沒有影像軌'
            frags.append((o, s + top[i + 1][2], t0))
            i += 2
        else:
            i += 1
    stream_end = frags[-1][0] + frags[-1][1]     # 後面只剩 mfra（隨機存取索引），頁面用不到

jinfo, vst, ast = info(src)
dur = float(jinfo['format']['duration'])
init_size = init[1]

# ── 2. 切段：每段 = init ＋連續分片，總大小 ≤ MAX ──
# --ramp：前兩段切小（3、6 MiB），按下播放後很快就有畫面
RAMP = [3 * 1024 * 1024, 6 * 1024 * 1024] if '--ramp' in sys.argv else []
parts, cur = [], []
for fr in frags:
    size_now = init_size + sum(x[1] for x in cur)
    cap = RAMP[len(parts)] if len(parts) < len(RAMP) else MAX
    if cur and size_now + fr[1] > cap:
        parts.append(cur)
        cur = []
    cur.append(fr)
parts.append(cur)
assert all(init_size + sum(x[1] for x in p) <= MAX for p in parts), '有單一分片超過上限，關鍵格間距要縮短'

man_parts, where = [], []                        # where[k] = (這段在 stream 裡的起點, 終點)
with open(src, 'rb') as f:
    f.seek(0)
    init_bytes = f.read(init_size)
    for k, p in enumerate(parts):
        a, b = p[0][0], p[-1][0] + p[-1][1]
        f.seek(a)
        body = f.read(b - a)
        name = f'p{k:02d}.mp4'
        with open(os.path.join(out, name), 'wb') as g:
            g.write(init_bytes)
            g.write(body)
        where.append((a, b))
        t1 = parts[k + 1][0][2] if k + 1 < len(parts) else dur
        man_parts.append(dict(u=name, t0=round(p[0][2], 4), t1=round(t1, 4), n=init_size + b - a))

# ── 3. 一般 MP4（faststart）與組裝配方 ──
reg = os.path.join(out, '_regular.mp4')
subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', src, '-c', 'copy', '-movflags', '+faststart', reg], check=True)
ps, pr = probe(src), probe(reg)
assert set(ps) == set(pr), (ps.keys(), pr.keys())
pairs = []                                       # (一般檔位移, stream 位移, 長度)
for s in ps:
    assert len(ps[s]) == len(pr[s]), (s, len(ps[s]), len(pr[s]))
    for (p0, n0), (p1, n1) in zip(ps[s], pr[s]):
        assert n0 == n1, (s, n0, n1)
        pairs.append((p1, p0, n0))
pairs.sort()
reg_size = os.path.getsize(reg)


def locate(g):
    """stream 的位移 → (段落編號, 段內位移)。"""
    for k, (a, b) in enumerate(where):
        if a <= g < b:
            return k, init_size + g - a
    raise AssertionError(g)


runs, head, pos = [], bytearray(), 0             # runs：(來源, 位移, 長度)，依輸出順序
with open(reg, 'rb') as f:
    def literal(a, b):
        f.seek(a)
        runs.append([0xFFFFFFFF, len(head), b - a])
        head.extend(f.read(b - a))
    for p1, p0, n in pairs:
        assert p1 >= pos, '封包重疊'
        if p1 > pos:
            literal(pos, p1)
        k, off = locate(p0)
        assert locate(p0 + n - 1)[0] == k, '封包跨段'
        last = runs[-1] if runs else None
        if last and last[0] == k and last[1] + last[2] == off:
            last[2] += n
        else:
            runs.append([k, off, n])
        pos = p1 + n
    if pos < reg_size:
        literal(pos, reg_size)
assert sum(r[2] for r in runs) == reg_size

# head 與 recipe 包成一個 JSON（base64）：頁面旁的 .bin 檔在某些檢視環境抓不到（HTTP 415），JSON 一定抓得到
import base64
recipe = struct.pack('<I', len(runs)) + b''.join(struct.pack('<III', *r) for r in runs)
json.dump(dict(head=base64.b64encode(bytes(head)).decode(), recipe=base64.b64encode(recipe).decode()), open(os.path.join(out, 'pack.json'), 'w'))

# ── 4. 驗證：照配方重組，和 ffmpeg 的一般 MP4 逐位元相同 ──
h_ref = hashlib.sha256()
with open(reg, 'rb') as f:
    for blk in iter(lambda: f.read(1 << 22), b''):
        h_ref.update(blk)
h_new = hashlib.sha256()
handles = [open(os.path.join(out, m['u']), 'rb') for m in man_parts]
for k, off, n in runs:
    if k == 0xFFFFFFFF:
        h_new.update(bytes(head[off:off + n]))
    else:
        handles[k].seek(off)
        h_new.update(handles[k].read(n))
for h in handles:
    h.close()
assert h_ref.hexdigest() == h_new.hexdigest(), '重組結果和一般 MP4 不一致'
os.remove(reg)

prof = {'High': '64', 'Main': '4D', 'Baseline': '42', 'Constrained Baseline': '42'}[vst['profile']]
codec = f"avc1.{prof}00{int(vst['level']):02X}"
man = dict(dur=round(dur, 4), mime=f'video/mp4; codecs="{codec}, mp4a.40.2"', w=vst['width'], h=vst['height'],
           fps=vst['avg_frame_rate'], parts=man_parts, file=dict(size=reg_size, sha256=h_ref.hexdigest(), head=len(head), runs=len(runs)))
json.dump(man, open(os.path.join(out, 'manifest.json'), 'w'), ensure_ascii=False)
tot = sum(m['n'] for m in man_parts)
print(f'{len(man_parts)} 段，共 {tot/1e6:.1f} MB（最大一段 {max(m["n"] for m in man_parts)/1048576:.2f} MiB）；分片 {len(frags)} 個；'
      f'一般 MP4 {reg_size/1e6:.1f} MB，配方 {len(runs)} 筆、head {len(head)/1024:.0f} KB；重組 sha256 相同 ✓；{man["mime"]}；總長 {dur:.3f} 秒')
