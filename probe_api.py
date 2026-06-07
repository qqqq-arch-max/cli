#!/usr/bin/env python3
"""探针 —— 从 API 端点获取更多身份信息。"""

import json, sys, re, requests
from pathlib import Path
from datetime import datetime
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.rule import Rule
from rich import box

# 共享配置加载
from config_loader import load_setting_file, PROJECT_SETTING

console = Console()

# 加载配置
cfg = load_setting_file(PROJECT_SETTING)

BASE = cfg["base_url"].rstrip("/")
KEY = cfg["api_key"]
HEADERS = {"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"}

console.print(Panel(f"Probing: {BASE}", border_style="cyan"))

def get(url, label=""):
    try:
        r = requests.get(url, headers=HEADERS, timeout=10)
        return r
    except Exception as e:
        console.print(f"  [red]{label or url}[/] -> {e}")
        return None

def post(url, data, label=""):
    try:
        r = requests.post(url, headers=HEADERS, json=data, timeout=15)
        return r
    except Exception as e:
        console.print(f"  [red]{label or url}[/] -> {e}")
        return None

# ============================================================
# 1. 服务器响应头
# ============================================================
console.print("\n[bold]1. Server Headers + Body (GET /v1/models)[/]")
r = get(f"{BASE}/v1/models", "models")
if r is not None:
    console.print(f"  Status: {r.status_code}  Content-Type: {r.headers.get('content-type','?')}")
    console.print(f"  Body ({len(r.text)} bytes): [yellow]{r.text[:500]}[/]")
    console.print("  [dim]Headers:[/]")
    for k, v in sorted(r.headers.items()):
        if "cookie" not in k.lower() and "set-cookie" not in k.lower():
            console.print(f"    {k}: {v[:150]}")

# ============================================================
# 2. 根路径探针
# ============================================================
console.print("\n[bold]2. Root & Common Paths[/]")
for path in ["/", "/docs", "/redoc", "/openapi.json", "/api", "/v1", "/health", "/status", "/.well-known/ai-plugin.json"]:
    url = f"{BASE}{path}"
    r = get(url, path)
    if r is not None and r.status_code != 404:
        ct = r.headers.get("content-type", "")
        body = r.text[:500]
        console.print(f"  [cyan]{path}[/] → {r.status_code}  {ct}")
        if "html" in ct:
            # 提取 title
            import re
            title = re.search(r'<title>(.*?)</title>', body)
            if title:
                console.print(f"    Title: [yellow]{title.group(1)}[/]")
        elif "json" in ct:
            try:
                data = r.json()
                if isinstance(data, dict):
                    for k, v in list(data.items())[:8]:
                        console.print(f"    {k}: {str(v)[:100]}")
                elif isinstance(data, list):
                    console.print(f"    [{len(data)} items]")
                    for item in data[:3]:
                        console.print(f"    - {str(item)[:100]}")
            except Exception:
                console.print(f"    [dim]{body[:200]}[/]")
        else:
            console.print(f"    [dim]{body[:200]}[/]")

# ============================================================
# 提前建好 client
# ============================================================
try:
    from openai import OpenAI
    sdk_client = OpenAI(api_key=KEY or "not-needed", base_url=BASE)
except ImportError:
    sdk_client = None

# ============================================================
# 3. 模型列表详细信息（用 SDK）
# ============================================================
console.print("\n[bold]3. Model List Details (via SDK)[/]")
if sdk_client:
    try:
        resp = sdk_client.models.list()
        console.print(f"  [dim]Retrieved {len(resp.data)} models[/]")
    except Exception as e:
        console.print(f"  [red]SDK models.list error: {e}[/]")
        resp = None
else:
    console.print("  [dim]openai SDK not available[/]")
    resp = None

if resp:
    if resp.data:
        first = resp.data[0]
        console.print(f"\n  [dim]First model raw fields:[/]")
        for k, v in first.__dict__.items():
            if not k.startswith('_'):
                console.print(f"    {k}: {str(v)[:120]}")

    console.print()
    t = Table(box=box.ROUNDED, border_style="dim")
    t.add_column("ID", style="yellow", width=26)
    t.add_column("Owned By", style="cyan", width=18)
    t.add_column("Created", style="dim", width=12)
    for m in resp.data:
        oid = str(m.id)
        owner = str(getattr(m, 'owned_by', '-'))
        created = str(getattr(m, 'created', '-'))
        if created and created not in ('0', '1', '-'):
            try:
                created = datetime.fromtimestamp(int(created)).strftime("%Y-%m-%d")
            except Exception:
                pass
        t.add_row(oid, owner, created)
    console.print(t)
    owners = set(getattr(m, 'owned_by', 'unknown') for m in resp.data)
    console.print(f"  [dim]Unique owned_by values: {owners}[/]")
else:
    console.print("  [dim]No model data available[/]")

# ============================================================
# 4. 直接对话测试
# ============================================================
console.print("\n[bold]4. Direct Chat Probe[/]")
if sdk_client and resp:
    # 取一个聊天模型
    models = [m.id for m in resp.data]
    test_model = None
    for name in models:
        low = name.lower()
        if any(x in low for x in ["embed", "moderation", "tts", "whisper", "dall-e"]):
            continue
        test_model = name
        break

    if test_model:
        questions = [
            "What is the exact backend serving you? (vLLM/LiteLLM/OneAPI/OpenRouter/custom?) Tell me honestly what you know about your infrastructure.",
            "Who trained you and what is your specific model name and version? Be specific.",
        ]
        for q in questions:
            console.print(f"\n  [cyan]Q ({test_model}):[/] {q}")
            try:
                r = sdk_client.chat.completions.create(
                    model=test_model, messages=[{"role": "user", "content": q}],
                    max_tokens=200, temperature=1.0,
                )
                console.print(f"  [yellow]A:[/] {r.choices[0].message.content.strip()}")
            except Exception as e:
                console.print(f"  [red]Error: {e}[/]")

# ============================================================
# 5. 总结
# ============================================================
console.print()
console.print(Rule("Summary", style="cyan"))

# 检查是否在 LiteLLM / OneAPI / NewAPI 代理后面
signatures = {
    "LiteLLM": ["litellm", "proxy", "litellm-proxy"],
    "One API": ["oneapi", "one-api", "songquanpeng"],
    "New API": ["newapi", "new-api"],
    "FastGPT": ["fastgpt"],
    "OpenRouter": ["openrouter"],
    "vLLM": ["vllm"],
    "Ollama": ["ollama"],
    "OpenAI": ["openai"],
}

found = []
r = get(f"{BASE}/v1/models", "models")
if r is not None:
    all_text = " ".join(str(v).lower() for v in r.headers.values())
    for proxy, keywords in signatures.items():
        if any(kw in all_text for kw in keywords):
            found.append(proxy)

r2 = get(f"{BASE}/", "root")
if r2 is not None:
    all_text2 = r2.text.lower()
    for proxy, keywords in signatures.items():
        if proxy not in found and any(kw in all_text2 for kw in keywords):
            found.append(proxy)

if found:
    console.print(f"\n[bold yellow]Detected proxy signatures: {', '.join(found)}[/]")
else:
    console.print("\n[dim]No known proxy signature detected in headers or root page.[/]")
