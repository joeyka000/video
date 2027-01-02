# 大檔交付：私人播放頁（webplay）

成品超過 30 MiB、使用者又要「單一高畫質檔、不想自己接檔」時用。做法是把影片放進 claude.ai 的一個私人頁面：打開就串流播放完整影片、可跳章節，另有一顆按鈕把它存成單一的一般 MP4。

## 先問（每一支片都要問，不延用）

- 這是把影片放上 claude.ai（雲端）。私人、家庭、客戶未公開的內容，**先問使用者同不同意**；說清楚：頁面預設只有他的帳號能開、不會公開、隨時可以刪。
- 片子有版權音樂或私人畫面：提醒頁面不要開公開連結。
- 問他會用什麼裝置開（電腦瀏覽器沒有下載大小限制；Claude Android app 單檔上限 200 MiB）。

## 實測到的上限（2027-01）

| 管道 | 上限 | 備註 |
|---|---|---|
| 對話傳檔（SendUserFile） | 30 MiB／檔 | |
| Google Drive 連接器上傳 | 約 7 MB／檔 | 放不了影片；連到的可能是公司帳號，放之前先看 owner |
| Artifact 跟頁面一起發佈的檔案 | 32 MB／檔、每版合計 256 MB | `.bin` 這類檔在某些檢視環境抓不到（HTTP 415）→ 二進位資料包成 JSON（base64） |
| Artifact 素材庫（asset） | 32 MiB／檔、每個頁面合計 1 GiB、5000 檔 | 型別要是 mp4／webm 等；一次上傳最多 25 檔 |
| 頁面的下載（downloads 能力） | 電腦瀏覽器不限大小 | 會跳一個確認視窗；副檔名要在允許清單（mp4 可以） |

1 GiB 對 5–6 分鐘的片大約是 H.264 1080p60 18–22 Mbps；更長的片照比例降位元率。

## 流程

```
# 1. 母帶 → 串流檔（H.264＋AAC、分片 MP4、每 2 秒一個關鍵格；有顆粒的片加 -tune grain，兩段式控制大小）
ffmpeg -i master.mp4 -an -c:v libx264 -preset slow -tune grain -b:v 18000k -maxrate 27000k -bufsize 54000k \
       -profile:v high -level 4.2 -pix_fmt yuv420p -g 120 -pass 1 -passlogfile web/x264 -f null /dev/null
ffmpeg -i master.mp4 -c:v libx264 -preset slow -tune grain -b:v 18000k -maxrate 27000k -bufsize 54000k \
       -profile:v high -level 4.2 -pix_fmt yuv420p -g 120 -pass 2 -passlogfile web/x264 -c:a copy \
       -color_primaries bt709 -color_trc bt709 -colorspace bt709 -color_range tv \
       -movflags +frag_keyframe+empty_moov+default_base_moof web/stream.mp4

# 2. 切段＋算「一般 MP4」的組裝配方（會自己驗證：照配方重組 = ffmpeg 轉出的 faststart MP4，sha256 相同）
python VL/scripts/webplay_build.py web/stream.mp4 web/build --max-mib 16 --ramp

# 3. 先用 Artifact 發一個「準備中」的頁面拿到網址（capabilities: {assets:{}, downloads:true, ui:{claims:"all"}}）
# 4. 各段用 Artifact（asset: true、file_paths 每次 ≤ 25 檔）上傳；把回傳的 /_blob/<id> 寫成 blob_map.json
#    抄 id 時：從「上傳結果」和「素材庫清單」各抄一次互相比對，再用清單裡的 sha256 對本機檔
# 5. 組頁面，發佈到同一個網址（files 帶 pack.json、cover.jpg）
python VL/scripts/webplay_page.py web/build web/site --title 片名 --number 2026 --cover cover.jpg \
       --filename film_1080p60.mp4 --chapters chapters.json --blob web/blob_map.json
```

## 發佈前的檢查（artifact-emulator 技能）

- 測試圖卡版（`--local`，小檔）跑一遍：播放、跳章節、播到結尾、重播；`window.__selftest()` 回傳的 sha256 要等於索引裡的（下載重組正確）。
- 正片取前 150 MB 左右（`--local`，把 manifest 的 parts 截短）實播：看起播時間、掉格數、章節跳轉。
- 檢查環境的瀏覽器沒有 HEVC，串流一律用 H.264；`screen-wake-lock` 會被擋，只會留一行 console 訊息。
- 檢查不到的要寫進交付：使用者瀏覽器與網路下的實際播放順不順、存檔確認視窗之後的實際存檔。

## 播放頁怎麼運作（改範本前先知道）

- `templates/web_player.html`：MediaSource 串流；緩衝只留「現在這段＋後兩段」，看過的 6 秒後清掉（Chrome 的緩衝上限約 150 MB、Firefox 約 100 MB，所以每段 ≤ 16 MiB）。
- 每一段都是「初始化段＋幾個分片」，本身就是一支可播的 MP4（素材庫會檢查型別）。
- 下載不是另外放一份：`pack.json` 裡有一般 MP4 的檔頭與配方，頁面把各段的影音資料照配方排回去，和 ffmpeg 的 faststart MP4 逐位元相同，電視、手機都能播。
- 外觀是單一深色（暖黑、象牙白、香檳金）；換片要改色就改範本最上面的 `:root` 變數。封面上的播放鈕放在畫面 78% 高，避開置中的片名。
- `[hidden]{display:none!important}` 要留著：元件自己設了 `display` 時，`hidden` 屬性蓋不掉。
