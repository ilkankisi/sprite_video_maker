# Sprite Sheet Video Maker

Sprite sheet’i kolon/satıra göre parçalara ayırır, her parçayı dosyaya yazar, sonra videoyu bu dosyalardan birleştirir.

## Sekmeler

1. **Sprite Sheet → Video**: sprite sheet'ten video üretir.
2. **Video Birleştir**: videoları uç uca ekler.
3. **Video + Ses**: bir video ile bir ses dosyasını timeline üzerinde birleştirir.
   Kartlar sürüklenerek başlangıç zamanı, sağ kenardan çekiştirilerek süre değiştirilir.
   Kart kısalırsa medya hızlanır, uzarsa yavaşlar (`hız = orijinal süre / timeline süresi`).
   Ses hızı FFmpeg `atempo` ile pitch korunarak değişir; çıktı MP4 (H.264 + AAC) olur.
   FFmpeg PATH'te aranır; yoksa `tools/ffmpeg.exe` veya `imageio-ffmpeg` kullanılır.

## Akış

1. `cell = sheet_width÷columns × sheet_height÷rows`
2. Her hücre → `{video_stem}_frames/frame_001.png` …
3. Video = yalnızca bu PNG dosyalarının sıralı birleşimi (FPS kullanıcı değeri)

## Kurulum

```powershell
cd sprite_video_maker
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python app.py
```

## Çıktılar

- `output/output_video.mp4`
- `output/output_video_frames/frame_XXX.png`
- `output/output_video_last_frame.png`
- `output/debug_grid.png` (opsiyonel)
