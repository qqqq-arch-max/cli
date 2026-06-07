#!/usr/bin/env python3
"""测试生图模型。"""

import json, time, base64, re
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

BASE = cfg["base_url"].rstrip("/")
KEY = cfg["api_key"]
PROMPT = "A simple red circle on white background, minimal, clean"

def api_post(path, body):
    data = json.dumps(body).encode("utf-8")
    req = Request(
        f"{BASE}{path}",
        data=data,
        headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(req, timeout=120) as resp:
            return resp.status, json.loads(resp.read().decode())
    except Exception as e:
        return getattr(e, 'code', 0), {"error": str(e)}

def test_model(model_name):
    print(f"\n{'='*60}")
    print(f"  Model: {model_name}")
    print(f"{'='*60}")

    t0 = time.time()
    status, data = api_post("/v1/images/generations", {
        "model": model_name, "prompt": PROMPT, "n": 1, "size": "1024x1024",
    })
    elapsed = time.time() - t0
    print(f"  Status: {status}  Time: {elapsed:.1f}s")

    if status != 200:
        print(f"  Error: {json.dumps(data, ensure_ascii=False)[:300]}")
        return None

    # Show all top-level fields
    for k, v in data.items():
        if k != "data":
            print(f"  {k}: {str(v)[:200]}")

    if not data.get("data"):
        print("  No 'data' array in response")
        return None

    item = data["data"][0]
    print(f"  Fields: {list(item.keys())}")

    revised = item.get("revised_prompt", "")
    if revised:
        print(f"  revised_prompt: [{len(revised)} chars] {revised[:200]}...")

    url = item.get("url", "")
    b64 = item.get("b64_json", "")

    if url:
        print(f"  URL: {url[:120]}")
        # Check URL host
        host_match = re.search(r'https?://([^/]+)', url)
        if host_match:
            print(f"  URL host: {host_match.group(1)}")
        # Try to detect image type from URL
        if url.lower().endswith('.png'): print("  Format: PNG")
        elif url.lower().endswith('.jpg') or url.lower().endswith('.jpeg'): print("  Format: JPEG")
        elif url.lower().endswith('.webp'): print("  Format: WebP")
        else: print("  Format: unknown (no extension)")

        # Quick download to get size
        try:
            with urlopen(Request(url), timeout=30) as r:
                content = r.read()
            print(f"  Downloaded: {len(content)} bytes")
            # PNG header check
            if content[:4] == b'\x89PNG': print("  Verified: PNG")
            elif content[:2] == b'\xff\xd8': print("  Verified: JPEG")
            elif content[:4] == b'RIFF': print("  Verified: WebP")
            else: print(f"  Signature: {content[:8].hex()}")
            return {"type": "url", "size": len(content), "revised": bool(revised), "time": elapsed, "url_host": host_match.group(1) if host_match else "unknown"}
        except Exception as e:
            print(f"  Download error: {e}")
            return {"type": "url", "size": 0, "revised": bool(revised), "time": elapsed}

    elif b64:
        print(f"  b64_json: {len(b64)} chars")
        try:
            raw = base64.b64decode(b64)
            print(f"  Decoded: {len(raw)} bytes")
            if raw[:4] == b'\x89PNG': print("  Verified: PNG")
            elif raw[:2] == b'\xff\xd8': print("  Verified: JPEG")
            return {"type": "b64", "size": len(raw), "revised": bool(revised), "time": elapsed}
        except Exception as e:
            print(f"  Decode error: {e}")
            return None
    else:
        print("  No url or b64_json in response")
        return None


# ============================================================
print("Image Model Verification")
print(f"Endpoint: {BASE}")
print(f"Prompt: \"{PROMPT}\"\n")

models = ["gpt-image-1", "gpt-image-1.5", "gpt-image-2"]
results = {}

for m in models:
    r = test_model(m)
    results[m] = r
    time.sleep(0.3)

# ============================================================
print(f"\n{'='*60}")
print("  Comparison")
print(f"{'='*60}")
print(f"  {'Model':<20} {'Type':<6} {'Size':>8} {'Revised?':<10} {'Time':>8}")
print(f"  {'-'*20} {'-'*6} {'-'*8} {'-'*10} {'-'*8}")
for m, r in results.items():
    if r:
        print(f"  {m:<20} {r.get('type','?'):<6} {r.get('size',0):>8} {str(r.get('revised',False)):<10} {r.get('time',0):>7.1f}s")
    else:
        print(f"  {m:<20} FAILED")

# Analysis
print(f"\n{'='*60}")
print("  Analysis")
print(f"{'='*60}")

# Check if all have same characteristics
sizes = {r.get('size', 0) for r in results.values() if r}
types = {r.get('type', '?') for r in results.values() if r}
revised = {r.get('revised', False) for r in results.values() if r}
times = [r.get('time', 0) for r in results.values() if r]
url_hosts = {r.get('url_host', '') for r in results.values() if r}

if len(sizes) == 1 and len(types) == 1:
    print("\n  WARNING: All models return identical format and size.")
    print("  Likely the same backend model with different names.")

if len(revised) == 1 and True in revised:
    print("\n  'revised_prompt' detected -> DALL-E 3 signature")
    print("  DALL-E 3 always rewrites prompts for safety/style.")

if len(url_hosts) > 1:
    print(f"\n  Different CDN hosts: {url_hosts}")
    print("  Might indicate different backends or just CDN rotation.")

if all(r.get('revised') for r in results.values() if r):
    print("\n  All return revised_prompt -> ALL are DALL-E 3 (likely same model)")
elif not any(r.get('revised') for r in results.values() if r):
    print("\n  No revised_prompt -> NOT DALL-E 3 (could be DALL-E 2 or SD/Flux)")

if times:
    print(f"\n  Speed range: {min(times):.1f}s - {max(times):.1f}s")
    if max(times) - min(times) < 3:
        print("  Very consistent timing -> likely same backend")
