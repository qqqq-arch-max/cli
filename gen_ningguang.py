#!/usr/bin/env python3
"""Generate Ningguang - no body description at all."""
import json, time, base64
from pathlib import Path
from urllib.request import urlopen, Request

SETTING = Path(__file__).resolve().parent / "setting.json"
with open(SETTING, "r", encoding="utf-8") as f:
    raw = f.read().strip()
try:
    cfg = json.loads(raw)
except json.JSONDecodeError:
    lines = [l.strip() for l in raw.split("\n") if l.strip()]
    cfg = {"base_url": lines[0], "api_key": lines[1] if len(lines) > 1 else ""}

KEY = cfg["api_key"]
API_URL = cfg["base_url"].rstrip("/").replace("/v1", "") + "/images/generations"

# Ningguang with zero body description — model knows her design
PROMPT = (
    "Ningguang from Genshin Impact, platinum white long hair tied in a bun, "
    "sharp red eyes, wearing white and gold qipao dress, elegant expression, "
    "standing in Liyue jade chamber with floating golden geo crystals, "
    "warm amber lighting, highly detailed anime illustration"
)

print(f"Prompt ({len(PROMPT)} chars): {PROMPT}")

data = json.dumps({"model": "gpt-image-1", "prompt": PROMPT, "n": 1, "size": "1024x1024"}).encode()

req = Request(API_URL, data=data,
    headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"},
    method="POST")

t0 = time.time()
try:
    with urlopen(req, timeout=180) as resp:
        result = json.loads(resp.read().decode())
    elapsed = time.time() - t0
    print(f"OK! {elapsed:.1f}s")

    item = result["data"][0]
    revised = item.get("revised_prompt", "")
    if revised:
        print(f"Revised: {revised[:300]}...")

    b64 = item.get("b64_json", "")
    if b64:
        content = base64.b64decode(b64)
        print(f"Image: {len(content)} bytes")
        outdir = Path.home() / ".chatgpt_cli" / "sessions" / "ningguang" / "images"
        outdir.mkdir(parents=True, exist_ok=True)
        outpath = outdir / "ningguang_1.png"
        with open(outpath, "wb") as f:
            f.write(content)
        print(f"Saved: {outpath}")
    else:
        print("No b64_json in response")
except Exception as e:
    print(f"FAIL after {time.time()-t0:.1f}s: {e}")
