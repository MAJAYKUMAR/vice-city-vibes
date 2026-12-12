#!/usr/bin/env python3
"""Urgent GPU blur-band cut client (Vice City Vibes, 2026-12-11).

One command per clip. GPU runs only for the call and scales to zero
~60s after (Modal scaledown_window=60) — nothing stays warm.

Examples:
  python3 scripts/gpu_cut.py --source https://www.youtube.com/watch?v=MAkZ9PbEpWI \
      --start 1234 --end 1259 --title "This Robot HUMBLED Speed in Guangzhou" \
      --highlight HUMBLED,Guangzhou --out /tmp/clip.mp4
  python3 scripts/gpu_cut.py --file window.mp4 --start 0 --end 25 \
      --title "..." --subtitles-json @words.json --out /tmp/clip.mp4

subtitle_words JSON: [{"w": "chat", "s": 0.0, "e": 0.4}, ...] with
CLIP-relative timings. Without it, CUDA whisper derives subtitles
(--transcript is an optional hint). Env: MODAL_CUT_BLUR_URL overrides
the endpoint; MODAL_SHARED_SECRET sends X-Clipper-Auth if set.
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

DEFAULT_URL = ("https://maddukuriajaykumar05--vice-city-vibes-cutter-"
               "cut-blur.us-east.modal.run")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default="", help="YouTube/Twitch URL or ID")
    ap.add_argument("--file", default="", help="uploaded window file")
    ap.add_argument("--start", type=float, required=True)
    ap.add_argument("--end", type=float, required=True)
    ap.add_argument("--title", required=True)
    ap.add_argument("--highlight", default="",
                    help="comma-separated title words to colour")
    ap.add_argument("--subtitles-json", default="",
                    help='clip-relative words JSON, or @path')
    ap.add_argument("--transcript", default="")
    ap.add_argument("--crop-aspect", type=float, default=1.0,
                    help="picture w/h: 1.0 square (default, Ajay "
                         "2026-12-11), 1.25 wide, 0 = full 16:9")
    ap.add_argument("--crop-cx", type=float, default=0.5,
                    help="crop centre x as 0-1 fraction of source width")
    ap.add_argument("--out", required=True)
    ap.add_argument("--timeout", type=int, default=1200)
    a = ap.parse_args()
    if not a.source and not a.file:
        ap.error("--source or --file required")
    subs = None
    if a.subtitles_json:
        raw = (Path(a.subtitles_json[1:]).read_text()
               if a.subtitles_json.startswith("@") else a.subtitles_json)
        subs = json.loads(raw)
    fields = {"source": a.source, "start": a.start, "end": a.end,
              "title": a.title,
              "highlight": [x.strip() for x in a.highlight.split(",")
                            if x.strip()],
              "subtitle_words": subs, "transcript": a.transcript,
              "crop_aspect": a.crop_aspect, "crop_cx": a.crop_cx}
    url = os.environ.get("MODAL_CUT_BLUR_URL", DEFAULT_URL)
    headers = {}
    secret = os.environ.get("MODAL_SHARED_SECRET", "")
    if secret:
        headers["X-Clipper-Auth"] = secret
    if a.file:
        boundary = uuid.uuid4().hex
        body = b""
        for k, v in fields.items():
            if v is None or v == "" or v == []:
                continue
            val = json.dumps(v) if isinstance(v, (list, dict)) else str(v)
            body += (f"--{boundary}\r\nContent-Disposition: form-data; "
                     f'name="{k}"\r\n\r\n{val}\r\n').encode()
        data = Path(a.file).read_bytes()
        body += (f"--{boundary}\r\nContent-Disposition: form-data; "
                 f'name="file"; filename="{Path(a.file).name}"\r\n'
                 "Content-Type: video/mp4\r\n\r\n").encode() + data
        body += f"\r\n--{boundary}--\r\n".encode()
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
    else:
        body = json.dumps(fields).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers,
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=a.timeout) as r:
            qc = {k: r.headers.get(k) for k in
                  ("X-Safety-Verdict", "X-Copyright-Verdict", "X-Duration-S",
                   "X-Loudness-LUFS", "X-True-Peak-DBTP", "X-Render-S",
                   "X-Encoder", "X-Subtitle-Words")}
            payload = r.read()
    except urllib.error.HTTPError as e:
        print(f"GPU cut HTTP {e.code}: "
              f"{e.read()[:500].decode('utf-8', 'replace')}", file=sys.stderr)
        return 1
    if len(payload) < 10_000:
        print(f"GPU cut returned suspiciously small file "
              f"({len(payload)} bytes)", file=sys.stderr)
        return 1
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(payload)
    print(f"gpu cut: {out} ({len(payload)} bytes)")
    print("qc: " + json.dumps(qc))
    if qc.get("X-Safety-Verdict") == "BLOCK" or \
            qc.get("X-Copyright-Verdict") == "BLOCK":
        print("BLOCK verdict — hold this clip, never post it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
