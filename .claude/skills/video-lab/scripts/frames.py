#!/usr/bin/env python3
"""seek(t) 引擎的執行器：抽格、縮圖總覽、分段平行渲染、社群交付壓檔。

engine.py 約定（Python）：
  W, H, FPS, TOTAL          畫面尺寸、每秒格數、總長（秒）
  frame(t) -> np.uint8 (H, W, 3) RGB    只由 t 決定；不靠「上一格」的狀態
  可選 AUDIO = '路徑'        video 指令自動混入
  可選 MARKS = [(秒, '標籤'), ...]   sheet 指令的預設抽格點（每個段落、每個大招各一格）

  python frames.py still  engine.py 1.0,2.5,7          → <engine 目錄>/stills/<秒>.jpg
  python frames.py sheet  engine.py -o sheet.jpg        → 縮圖總覽（每格編號＋秒數）＋ sheet.review.json 評分表
         [--at 0.5,3,7 | --every 1.5 | --n 24] [--cols 6] [--width 270]
  python frames.py video  engine.py -o master.mp4 [--jobs 4] [--from 0 --to 10] [--audio a.wav] [--crf 14]
  python frames.py video engine.py -o qa/rough.mp4 --preset veryfast       # 粗剪、試渲：編碼快很多；母帶不加（預設 slow）
  python frames.py deliver master.mp4 -o post.mp4 [--max-mb 29] [--grain 3] [--zones 7.2-12:3] [--from 0 --to 43]
                                                        → HEVC 兩段式，壓在上傳上限內（雲端傳檔上限 30 MiB）
         --grain：壓檔前加一層很淡的動態顆粒（ffmpeg noise）。母帶的平滑漸層（片尾收色、暗場）沒有顆粒時用，
                  壓完 finish.py 量到色階 > 8 就加 --grain 3 重壓（finish.md〈八〉第 2 條）

正式渲染前一定先 sheet → 評分 → 修 → review.py gate 通過，再 video（見 references/review.md）。
"""
import argparse
import importlib.util
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def load(path):
    path = os.path.abspath(path)
    sys.path.insert(0, os.path.dirname(path))
    spec = importlib.util.spec_from_file_location('engine', path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    for k in ('W', 'H', 'FPS', 'TOTAL', 'frame'):
        if not hasattr(m, k):
            sys.exit(f'{path} 缺少 {k}（engine 約定見 frames.py 檔頭）')
    return m


def times_for(m, a):
    if a.at:
        return [float(x) for x in a.at.split(',')]
    if a.every:
        n = int(m.TOTAL / a.every)
        return [round(a.every * (i + 0.5), 3) for i in range(n)]
    if a.n:
        return [round(m.TOTAL * (i + 0.5) / a.n, 3) for i in range(a.n)]
    if getattr(m, 'MARKS', None):
        return [float(t) for t, _ in m.MARKS]
    return [round(m.TOTAL * (i + 0.5) / 24, 3) for i in range(24)]


def cmd_still(a):
    import cv2
    m = load(a.engine)
    d = a.out or os.path.join(os.path.dirname(os.path.abspath(a.engine)), 'stills')
    os.makedirs(d, exist_ok=True)
    for t in (float(x) for x in a.times.split(',')):
        p = os.path.join(d, f'{t:07.2f}.jpg')
        cv2.imwrite(p, m.frame(t)[..., ::-1], [cv2.IMWRITE_JPEG_QUALITY, 92])
        print(p)


def cmd_sheet(a):
    import review
    m = load(a.engine)
    ts = times_for(m, a)
    labels = dict(getattr(m, 'MARKS', []) or [])
    frames = [m.frame(t) for t in ts]
    review.make_sheet(frames, ts, a.out, cols=a.cols, width=a.width, labels=[labels.get(t, '') for t in ts],
                      source=os.path.abspath(a.engine))


def cmd_chunk(a):
    """內部用：渲一段寫成 mp4（無聲）。"""
    m = load(a.engine)
    n0, n1 = int(round(a.t0 * m.FPS)), int(round(a.t1 * m.FPS))
    # 引擎有 frame16(t)（uint16 RGB）就送 16-bit：降到 8-bit YUV 的那一步由編碼端做誤差擴散抖色，
    # 暗部的漸層（尤其色度）不會被量化成一圈一圈。沒有就照舊送 8-bit。
    deep = hasattr(m, 'frame16')
    get = m.frame16 if deep else m.frame
    # RGB→YUV 明確用 BT.709、限幅範圍，並寫進檔頭：不指定時 ffmpeg 用 BT.601 換算，HD 播放器卻當 BT.709 解，顏色會偏一點
    vf = 'scale=in_range=full:out_range=tv:out_color_matrix=bt709:flags=accurate_rnd+full_chroma_int' + (':sws_dither=ed' if deep else '') + ',format=yuv420p'
    enc = ['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgb48le' if deep else 'rgb24', '-s', f'{m.W}x{m.H}', '-r', str(m.FPS), '-i', '-',
           '-vf', vf, '-c:v', 'libx264', '-preset', a.preset, '-crf', str(a.crf)] + (['-tune', a.tune] if a.tune else []) + [
           '-color_primaries', 'bt709', '-color_trc', 'bt709', '-colorspace', 'bt709', '-color_range', 'tv', a.out]
    if a.threads:                                  # 每段一個行程：OpenCV 自己再開多執行緒會互搶核心（4 核跑 4 段時負載到 25）
        import cv2
        cv2.setNumThreads(a.threads)
    pr = subprocess.Popen(enc, stdin=subprocess.PIPE)
    for k in range(n0, n1):
        pr.stdin.write(get(k / m.FPS).tobytes())
        if (k - n0) % (m.FPS * 3) == 0:
            print(f'[{a.t0:.1f}–{a.t1:.1f}] {k / m.FPS:6.1f}s', flush=True)
    pr.stdin.close()
    if pr.wait():
        sys.exit('ffmpeg 失敗')


def cmd_video(a):
    m = load(a.engine)
    t0 = a.t_from
    t1 = a.to if a.to is not None else m.TOTAL
    fps = m.FPS
    # 依格數切段，邊界落在整格上，接起來不重複不缺格
    f0, f1 = int(round(t0 * fps)), int(round(t1 * fps))
    jobs = max(1, min(a.jobs, (f1 - f0) // fps or 1))
    cuts = [f0 + (f1 - f0) * i // jobs for i in range(jobs + 1)]
    tmp = tempfile.mkdtemp(prefix='frames_', dir=os.path.dirname(os.path.abspath(a.out)))
    procs, parts = [], []
    for i in range(jobs):
        p = os.path.join(tmp, f'p{i:02d}.mp4')
        parts.append(p)
        procs.append(subprocess.Popen([sys.executable, __file__, '_chunk', a.engine, '-o', p, '--t0', str(cuts[i] / fps),
                                       '--t1', str(cuts[i + 1] / fps), '--crf', str(a.crf), '--preset', a.preset, '--tune', a.tune,
                                       '--threads', str(a.threads if a.threads is not None else (1 if jobs > 1 else 0))]))
    bad = [i for i, pr in enumerate(procs) if pr.wait()]
    if bad:
        sys.exit(f'第 {bad} 段失敗；分段檔留在 {tmp}')
    lst = os.path.join(tmp, 'list.txt')
    with open(lst, 'w') as f:
        f.writelines(f"file '{p}'\n" for p in parts)
    audio = a.audio or getattr(m, 'AUDIO', None)
    cmd = ['ffmpeg', '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', lst]
    if audio:
        cmd += ['-ss', str(t0), '-i', audio, '-map', '0:v', '-map', '1:a', '-c:a', 'aac', '-b:a', '256k', '-shortest']
    cmd += ['-c:v', 'copy', '-movflags', '+faststart', a.out]
    subprocess.run(cmd, check=True)
    for p in parts + [lst]:
        os.remove(p)
    os.rmdir(tmp)
    print(a.out)


def probe_dur(path):
    r = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', path],
                       capture_output=True, text=True, check=True)
    return float(r.stdout)


def _zones(spec, t0, fps):
    """'7.2-12:3,73.8-75.7:2.5'（秒，母帶時間）→ x265 zones（格號，相對這次壓檔的起點）。"""
    out = []
    for item in filter(None, (x.strip() for x in (spec or '').split(','))):
        rng, b = item.split(':')
        s, e = (float(v) - t0 for v in rng.split('-'))
        if e <= 0:
            continue
        out.append(f'{max(0, int(s * fps))},{int(e * fps)},b={float(b):g}')
    return '/'.join(out)


def probe_fps(path):
    r = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=r_frame_rate', '-of', 'csv=p=0', path],
                       capture_output=True, text=True).stdout.strip().split(',')[0]
    n, d = (r.split('/') + ['1'])[:2]
    return float(n) / float(d)


def cmd_deliver(a):
    full = probe_dur(a.master)
    if not a.fps:                                  # 母帶影格率自己量。原本預設 24：30 fps 的母帶分段壓（--from/--to）時 -frames:v 少算，
        a.fps = probe_fps(a.master)                # 每段只有八成長、印出來的秒數卻是預期值（釜山手帳的上下集各少 20%，傳檔前量長度才發現）
    t0 = a.t_from or 0.0
    to_end = not a.t_to or a.t_to >= full - 0.05      # 壓到片尾就不要下 -t：兩段的格數會差一格，x265 第二段報 CU-tree stats 不完整
    dur = (full if to_end else a.t_to) - t0
    budget_kbit = a.max_mb * 1024 * 1024 * 8 / 1000 * 0.97
    vk = int(budget_kbit / dur - 192)
    if vk < 600:
        sys.exit(f'{dur:.0f} 秒要壓進 {a.max_mb} MB，影像只剩 {vk} kbps，畫質會崩：改短或改用雲端連結交付')
    vk = min(vk, a.cap_kbps)
    log = os.path.join(tempfile.mkdtemp(), 'x265')
    vf = ['-vf', f'noise=alls={a.grain}:allf=t+u'] if a.grain > 0 else []
    cut = (['-ss', f'{t0:.3f}'] if t0 else []) + ['-i', a.master] + ([] if to_end else ['-t', f'{dur:.3f}'])
    if a.t_from or a.t_to:                         # 分段時兩段都鎖同一個格數（片尾那段少壓一格），x265 第二段才不會報 CU-tree stats 不完整
        cut += ['-frames:v', str(int(round(dur * a.fps)) - (1 if to_end else 0))]
    base = ['ffmpeg', '-v', 'error', '-y'] + cut + vf + ['-c:v', 'libx265', '-preset', 'slow', '-b:v', f'{vk}k', '-tag:v', 'hvc1',
            '-pix_fmt', 'yuv420p', '-color_primaries', 'bt709', '-color_trc', 'bt709', '-colorspace', 'bt709']
    # aq-mode=3：位元多分給暗部（暗部漸層不糊成色塊）；psy-rdoq=2：保留顆粒與紋理，不把它當雜訊抹平
    # 實測（finish.md〈四〉）：暗部漸層＋顆粒 0.016 壓 3.8 Mbps，色階 15.8 px → 3.0 px
    xp = 'aq-mode=3:aq-strength=1.2:psy-rdoq=2:log-level=error'
    # --zones：兩段式會把位元給細節多的格（煙火火花、顆粒），大片平滑的暗場反而被餓到出色階。
    # 實測（釜山煙火節 v2，1.67 Mbps）：暗城市那幾秒 b=3，整段檔案只多 12%，色階 47 → 4.7 px（整支拉到 4 Mbps 也只有 13.8 px）
    zs = _zones(a.zones, t0, a.fps)
    if zs:
        xp += f':zones={zs}'
    subprocess.run(base + ['-x265-params', f'pass=1:stats={log}:{xp}', '-an', '-f', 'null', '/dev/null'], check=True)
    subprocess.run(base + ['-x265-params', f'pass=2:stats={log}:{xp}', '-c:a', 'aac', '-b:a', '192k',
                           '-movflags', '+faststart', a.out], check=True)
    mb = os.path.getsize(a.out) / 1024 / 1024
    got = probe_dur(a.out)
    print(f'{a.out}  {mb:.1f} MiB  影像 {vk} kbps  {got:.1f} 秒')
    if abs(got - dur) > 0.15:                      # 印的是量到的長度，不是預期值；對不上就報錯
        sys.exit(f'長度不對：預期 {dur:.2f} 秒、實際 {got:.2f} 秒（母帶 {a.fps:g} fps）')
    if mb > a.max_mb:
        sys.exit('超過上限：把 --max-mb 調小再跑一次')


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = p.add_subparsers(dest='cmd', required=True)
    s = sp.add_parser('still')
    s.add_argument('engine')
    s.add_argument('times')
    s.add_argument('-o', '--out')
    s = sp.add_parser('sheet')
    s.add_argument('engine')
    s.add_argument('-o', '--out', required=True)
    s.add_argument('--at')
    s.add_argument('--every', type=float)
    s.add_argument('--n', type=int)
    s.add_argument('--cols', type=int, default=6)
    s.add_argument('--width', type=int, default=270)
    s = sp.add_parser('video')
    s.add_argument('engine')
    s.add_argument('-o', '--out', required=True)
    s.add_argument('--jobs', type=int, default=os.cpu_count() or 4)
    s.add_argument('--from', dest='t_from', type=float, default=0.0)
    s.add_argument('--to', type=float)
    s.add_argument('--audio')
    s.add_argument('--crf', type=int, default=14)
    s.add_argument('--preset', default='slow', help='x264 preset。粗剪、試渲用 veryfast（編碼快 5 倍以上，檔案大一點）；母帶用 slow')
    s.add_argument('--tune', default='', help='x264 tune（有顆粒的母帶用 grain：顆粒不會被當雜訊抹掉，檔案會大）')
    s.add_argument('--threads', type=int, default=None, help='每段行程的 OpenCV 執行緒數（預設：多段時 1）')
    s = sp.add_parser('_chunk')
    s.add_argument('engine')
    s.add_argument('-o', '--out', required=True)
    s.add_argument('--t0', type=float, required=True)
    s.add_argument('--t1', type=float, required=True)
    s.add_argument('--crf', type=int, default=14)
    s.add_argument('--preset', default='slow')
    s.add_argument('--tune', default='')
    s.add_argument('--threads', type=int, default=0)
    s = sp.add_parser('deliver')
    s.add_argument('master')
    s.add_argument('-o', '--out', required=True)
    s.add_argument('--max-mb', type=float, default=29)
    s.add_argument('--cap-kbps', type=int, default=12000, help='短片不必塞滿上限')
    s.add_argument('--grain', type=int, default=0, help='壓檔前加動態顆粒（0–255 尺度的振幅；3 = 很淡）')
    s.add_argument('--zones', default='', help='暗場加碼：「起-迄:倍率,…」（秒，母帶時間），例 7.2-12:3,73.8-75.7:2.5；照 finish.py 的色階欄挑 > 20 px 的鏡頭')
    s.add_argument('--fps', type=float, default=None, help='母帶影格率（換算 zones 與分段的格號；預設用 ffprobe 量）')
    s.add_argument('--from', dest='t_from', type=float, default=None, help='只壓一段（分段交付高畫質版）')
    s.add_argument('--to', dest='t_to', type=float, default=None)
    a = p.parse_args()
    {'still': cmd_still, 'sheet': cmd_sheet, 'video': cmd_video, '_chunk': cmd_chunk, 'deliver': cmd_deliver}[a.cmd](a)


if __name__ == '__main__':
    main()
