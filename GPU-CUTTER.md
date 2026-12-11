# GPU cutter — urgent blur-band Shorts (Modal)

Wired 2026-12-11 (Ajay: GPU only when required, stop it when done).
Modal app `vice-city-vibes-cutter`, workspace `maddukuriajaykumar05`.
The GPU container starts on invocation and scales to zero ~60s after
the call (`scaledown_window=60`, `max_containers=3`) — nothing is kept
warm or idle. Health endpoint is CPU-only.

## Invoke (one command per clip)

**File-upload mode is the reliable route.** URL mode (`--source`)
depends on yt-dlp from Modal's datacenter IPs, which YouTube often
blocks (bot wall / SABR-only formats); it fails fast with a clear
502 error naming the problem instead of hanging. Download the window
locally first, then upload it:

```bash
cd ~/workspace/gta-test/clipper-engine
python3 scripts/gpu_cut.py --file window.mp4 --start 0 --end 25 \
  --title "This Robot HUMBLED Speed in Guangzhou" \
  --highlight HUMBLED,Guangzhou \
  --subtitles-json @words.json --out /tmp/clip.mp4
```

URL mode (try it; fall back to `--file` on a 502):

```bash
python3 scripts/gpu_cut.py \
  --source https://www.youtube.com/watch?v=MAkZ9PbEpWI \
  --start 1234 --end 1259 \
  --title "This Robot HUMBLED Speed in Guangzhou" \
  --highlight HUMBLED,Guangzhou \
  --out /tmp/clip.mp4
```

- `--subtitles-json`: clip-relative words `[{"w":"chat","s":0.0,"e":0.4}]`.
  Omit it and CUDA faster-whisper (small) derives subtitles from a
  16kHz WAV extract (VAD pass, then no-VAD retry if it returns zero
  words); `--transcript "..."` is an optional hint for that pass.
  The `X-Subtitle-Words` QC header reports how many words rendered —
  0 means the bottom band is empty, hold and investigate.
- Output: finished 1080x1920 blur-band Short — 16:9 picture centred
  unreframed, persistent title in the top band (highlight words
  coloured), subtitles in the bottom band, "Vice City Vibes"
  watermark bottom-right, best quality (NVENC cq17, no bitrate cap —
  Ajay 2026-12-11; expect large files, ~96MB per 25s at 60fps),
  source fps up to 60,
  Lanczos + unsharp, measured-gain loudness to -14 LUFS with limiter
  (true peak target ≤ -1.3 dBTP), faststart.
- The command prints QC from response headers: safety verdict,
  copyright verdict, duration, loudness, true peak, render seconds,
  encoder. A BLOCK verdict means hold the clip — never post it.
- Env overrides: `MODAL_CUT_BLUR_URL`, `MODAL_SHARED_SECRET`
  (sent as `X-Clipper-Auth` when set; the endpoint enforces it only
  if the same secret is set on the Modal app).

Endpoint: `POST https://maddukuriajaykumar05--vice-city-vibes-cutter-cut-blur.us-east.modal.run`
(JSON or multipart form: `source`/`file`, `start`, `end`, `title`,
`highlight`, `subtitle_words`, `transcript`).
Health: `GET https://maddukuriajaykumar05--vice-city-vibes-cutter-health.us-east.modal.run`

## Deploy

This VM cannot reach Modal's gRPC (egress proxy), so deploys run on
GitHub Actions: pushing `modal_app.py`,
`src/clipper/api/modal_standalone.py`, or
`.github/workflows/deploy-modal.yml` to `main` triggers
`.github/workflows/deploy-modal.yml`, which runs
`modal deploy modal_app.py` with the `MODAL_TOKEN_ID` /
`MODAL_TOKEN_SECRET` repo secrets and smoke-checks `/health`.
Manual redeploy: run that workflow from the Actions tab
(workflow_dispatch), or the older `modal-control.yml` with
action=deploy. Stop everything: `modal-control.yml` action=stop.

## Cost notes

T4 GPU billed per second while a call runs (plus ~60s scaledown
tail); CPU health checks are negligible. No warm container is kept.
Cold start adds image/model download time on the first call after
idle — supplying `--subtitles-json` skips the Whisper model download.
