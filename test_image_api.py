#!/usr/bin/env python3
"""Try to generate image via all available paths on this API."""
import json, sys, base64, time
from pathlib import Path
from urllib.request import urlopen, Request
from openai import OpenAI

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
client = OpenAI(api_key=KEY, base_url=BASE)

PROMPT = "A simple red circle on white background, minimal clean"
MODEL = "gpt-image-2"

print(f"Base: {BASE}")
print(f"Model: {MODEL}")

# Approach 1: SDK images.generate
print("\n--- Approach 1: SDK images.generate ---")
try:
    resp = client.images.generate(model=MODEL, prompt=PROMPT, n=1, size="1024x1024")
    print(f"SUCCESS! URL: {resp.data[0].url[:100]}")
except Exception as e:
    print(f"FAIL: {e}")

# Approach 2: Direct POST to /v1/images/generations
print("\n--- Approach 2: POST /v1/images/generations ---")
try:
    data = json.dumps({"model": MODEL, "prompt": PROMPT, "n": 1, "size": "1024x1024"}).encode()
    req = Request(f"{BASE}/v1/images/generations", data=data,
                  headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"},
                  method="POST")
    with urlopen(req, timeout=30) as r:
        print(f"SUCCESS! Status: {r.status}, Body: {r.read().decode()[:200]}")
except Exception as e:
    print(f"FAIL: {e}")

# Approach 3: POST to /images/generations (no /v1)
print("\n--- Approach 3: POST /images/generations ---")
try:
    data = json.dumps({"model": MODEL, "prompt": PROMPT, "n": 1, "size": "1024x1024"}).encode()
    # Take base without /v1
    base_no_v1 = BASE.replace("/v1", "").rstrip("/")
    req = Request(f"{base_no_v1}/images/generations", data=data,
                  headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"},
                  method="POST")
    with urlopen(req, timeout=30) as r:
        print(f"SUCCESS! Status: {r.status}, Body: {r.read().decode()[:200]}")
except Exception as e:
    print(f"FAIL: {e}")

# Approach 4: Chat completions with image model
print("\n--- Approach 4: Chat completions ---")
try:
    r = client.chat.completions.create(
        model=MODEL,
        messages=[{"role": "user", "content": "Generate an image of: " + PROMPT}],
        max_tokens=200
    )
    print(f"SUCCESS! Response: {r.choices[0].message.content[:300]}")
except Exception as e:
    print(f"FAIL: {e}")

# Approach 5: SDK with base_url + /v1 explicitly
print("\n--- Approach 5: SDK base_url + /v1 ---")
try:
    c2 = OpenAI(api_key=KEY, base_url=BASE + "/v1")
    resp = c2.images.generate(model=MODEL, prompt=PROMPT, n=1, size="1024x1024")
    print(f"SUCCESS! URL: {resp.data[0].url[:100]}")
except Exception as e:
    print(f"FAIL: {e}")
