#!/usr/bin/env python3
"""
ChatGPT CLI --- OpenAI API compatible terminal chat client.
"""

import os, sys, json, base64, re, ast, math as _math, subprocess, threading, uuid
from pathlib import Path
from datetime import datetime
from urllib.request import urlretrieve

# 共享配置加载
from config_loader import (
    load_setting_file, load_merged_config, collect_sources,
    PROJECT_SETTING, CONFIG_DIR, CONFIG_FILE,
)

# 多提供商抽象层
from providers import PROVIDER_REGISTRY, get_provider, default_model, reset_provider, ChatMessage

# 内置 MCP 工具 (web_search, web_fetch)
from mcp.builtin_tools import BUILTIN_TOOL_DEFS, execute_builtin_tool as _exec_builtin

try:
    from rich.console import Console
    from rich.markdown import Markdown
    from rich.panel import Panel
    from rich.table import Table
    from rich.prompt import Prompt
    from rich.live import Live
    from rich.spinner import Spinner
    from rich.text import Text
    from rich.rule import Rule
    from rich import box
except ImportError:
    print("Please install dependencies: pip install openai rich")
    sys.exit(1)

try:
    from openai import OpenAI
except ImportError:
    print("Please install dependencies: pip install openai rich")
    sys.exit(1)

console = Console()
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# ============================================================
# Math verification engine
# ============================================================

_MATH_SAFE_NODES = (ast.Expression, ast.Expr, ast.BinOp, ast.UnaryOp, ast.Constant,
                    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod, ast.Pow,
                    ast.USub, ast.UAdd, ast.Call, ast.Name, ast.Attribute,
                    ast.Load, ast.Tuple, ast.List)

_MATH_SAFE_NAMES = {
    "abs": abs, "round": round, "min": min, "max": max,
    "int": int, "float": float, "sum": sum,
    "pi": _math.pi, "e": _math.e, "tau": _math.tau,
    "sqrt": _math.sqrt, "pow": pow,
    "sin": _math.sin, "cos": _math.cos, "tan": _math.tan,
    "asin": _math.asin, "acos": _math.acos, "atan": _math.atan, "atan2": _math.atan2,
    "sinh": _math.sinh, "cosh": _math.cosh, "tanh": _math.tanh,
    "log": _math.log, "log2": _math.log2, "log10": _math.log10,
    "exp": _math.exp, "expm1": _math.expm1,
    "degrees": _math.degrees, "radians": _math.radians,
    "ceil": _math.ceil, "floor": _math.floor, "trunc": _math.trunc,
    "factorial": _math.factorial, "gcd": _math.gcd, "lcm": _math.lcm,
    "perm": _math.perm, "comb": _math.comb,
    "isclose": _math.isclose, "isfinite": _math.isfinite, "isinf": _math.isinf, "isnan": _math.isnan,
}

def _math_safe_eval(expr_str):
    """Safely evaluate a mathematical expression. Returns (result, None) or (None, error_str)."""
    # Normalize: replace ^ with **
    cleaned = expr_str.strip().replace("^", "**")
    # Replace × ÷ with * /
    cleaned = cleaned.replace("×", "*").replace("÷", "/")
    try:
        tree = ast.parse(cleaned, mode="eval")
    except SyntaxError:
        return None, f"Syntax error in: {expr_str[:60]}"
    # Validate all nodes are safe
    for node in ast.walk(tree):
        if not isinstance(node, _MATH_SAFE_NODES):
            return None, f"Unsafe operation: {type(node).__name__}"
    try:
        result = eval(compile(tree, "<math>", "eval"), {"__builtins__": {}}, _MATH_SAFE_NAMES)
        return result, None
    except Exception as e:
        return None, str(e)

# Patterns for detecting math in responses
_MATH_PATTERNS = [
    # "= 42" or "= -3.14" at end of line/sentence
    (re.compile(r'=\s*(-?\d+\.?\d*(?:[eE][+-]?\d+)?)\s*(?:[,;.]|\n|$)'), r'= \1'),
    # "结果是 42" / "result is 42"
    (re.compile(r'(?:结果(?:是|为|等于)|result\s+is|answer\s+is|equals?)\s*(-?\d+\.?\d*(?:[eE][+-]?\d+)?)'), None),
    # Code blocks with math: ```python\n...expr...\n```
    (re.compile(r'```(?:python|py)?\s*\n(.*?)\n\s*```', re.DOTALL), None),
]

def verify_math_in_response(text):
    """Scan assistant response for math claims and verify. Returns list of correction strings."""
    corrections = []
    # Pattern 1: "= NUMBER" claims
    pattern1 = re.compile(r'(?:^|\s)=\s*(-?\d+\.?\d*(?:[eE][+-]?\d+)?)\s*([,;.\n]|$)')
    for m in pattern1.finditer(text):
        claimed = m.group(1)
        # Find the expression before the = sign (within ~200 chars)
        start = max(0, m.start() - 200)
        prefix = text[start:m.start()]
        # Extract the last math-like expression before =
        expr_match = re.search(r'([\d\s+\-*/().×÷^%!eE\w\s,]{3,})$', prefix)
        if expr_match:
            expr = expr_match.group(1).strip().rstrip("=").strip()
            if expr and re.search(r'\d', expr):
                result, err = _math_safe_eval(expr)
                if err is None and result is not None:
                    try:
                        claimed_val = float(claimed)
                        if not _math.isclose(result, claimed_val, rel_tol=1e-9, abs_tol=1e-12):
                            corrections.append(f"⚠️ `{expr}` = **{result}** (model claimed {claimed})")
                    except ValueError:
                        pass
    return corrections

def format_math_result(expr_str):
    """Evaluate and return a formatted result string."""
    result, err = _math_safe_eval(expr_str)
    if err:
        return f"[red]Error: {err}[/]"
    if isinstance(result, float):
        if result == int(result) and abs(result) < 1e15:
            return str(int(result))
        return f"{result:.10g}"
    return str(result)

# ============================================================
# Paths
# ============================================================
SESSIONS_DIR = CONFIG_DIR / "sessions"
PRESETS_FILE = CONFIG_DIR / "presets.json"
SKILLS_DIR = CONFIG_DIR / "skills"
MCP_FILE = CONFIG_DIR / "mcp.json"
PROJECT_DIR = Path(__file__).resolve().parent

# Alias for backward compatibility with internal calls
load_config = load_merged_config

def save_config(config):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2, ensure_ascii=False)

# ============================================================
# Presets (Agent system prompt templates)
# ============================================================

DEFAULT_PRESETS = [
    {"name": "Default", "description": "无特殊 System Prompt", "system_prompt": ""},
    {"name": "Coder", "description": "编程助手，简洁回复", "system_prompt": "You are a senior software engineer. Reply concisely with working code. Minimize explanation; maximize correctness."},
    {"name": "Translator", "description": "中英互译专家", "system_prompt": "You are a professional translator. Translate naturally between Chinese and English. Output only the translation, no explanations."},
    {"name": "Writer", "description": "写作助手，风格优雅", "system_prompt": "You are an experienced writer and editor. Help with clear, concise, and engaging writing in any requested style."},
]

def load_presets():
    if PRESETS_FILE.exists():
        try:
            with open(PRESETS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return list(DEFAULT_PRESETS)

def save_presets(presets):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with open(PRESETS_FILE, "w", encoding="utf-8") as f:
        json.dump(presets, f, indent=2, ensure_ascii=False)

def get_active_preset(config):
    name = config.get("active_preset", "Default")
    presets = load_presets()
    for p in presets:
        if p["name"] == name:
            return p
    return presets[0] if presets else {"name": "Default", "system_prompt": ""}

# ============================================================
# Skills (file-based capability extensions)
# ============================================================

BUILTIN_SKILLS = {
    "math": {
        "name": "Math",
        "description": "精确数学计算与验证。使用 Python 计算引擎，支持代数、三角、微积分。",
        "body": "You have access to a math verification engine. When performing calculations, show your work step by step. The system will automatically verify any numeric results you output after `=`. Use precise mathematical notation.",
    },
    "coder": {
        "name": "Coder",
        "description": "编程与代码审查。精通 Python/JS/Shell，输出可运行代码。",
        "body": "You are a senior software engineer. Write clean, working code. Prefer concrete solutions over explanations. Include error handling. Use the math engine for any calculations.",
    },
    "explain": {
        "name": "Explain",
        "description": "深入解释复杂概念。结构化、分层递进。",
        "body": "You are an expert teacher. Explain concepts from first principles. Use analogies, examples, and structured breakdowns. Build understanding layer by layer. Use math notation when relevant.",
    },
    "shell": {
        "name": "Shell",
        "description": "Shell 命令专家。给出安全、可执行的命令。",
        "body": "You are a shell scripting expert. Provide safe, tested shell commands. Explain what each command does. Warn about destructive operations. Prefer portable POSIX-compatible solutions.",
    },
}

def _ensure_builtin_skills():
    SKILLS_DIR.mkdir(parents=True, exist_ok=True)
    for slug, skill in BUILTIN_SKILLS.items():
        path = SKILLS_DIR / f"{slug}.md"
        if not path.exists():
            content = f"# {skill['name']}\n\n> {skill['description']}\n\n{skill['body']}\n"
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)

def list_skills():
    _ensure_builtin_skills()
    skills = []
    if SKILLS_DIR.exists():
        for f in sorted(SKILLS_DIR.glob("*.md")):
            slug = f.stem
            name = slug.capitalize()
            desc = ""
            try:
                with open(f, "r", encoding="utf-8") as fh:
                    first_line = fh.readline().lstrip("#").strip()
                    if first_line: name = first_line
                    for line in fh:
                        if line.startswith("> "):
                            desc = line[2:].strip()
                            break
            except Exception:
                pass
            skills.append({"slug": slug, "name": name, "description": desc, "path": str(f)})
    return skills

_skill_body_cache = {}  # slug -> body text

def load_skill_body(slug):
    """Load a skill body, with in-memory caching."""
    if slug in _skill_body_cache:
        return _skill_body_cache[slug]
    path = SKILLS_DIR / f"{slug}.md"
    if not path.exists():
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()
        # Strip the frontmatter (title line + description line)
        lines = content.split("\n")
        body_start = 0
        for i, line in enumerate(lines):
            if not line.startswith("#") and not line.startswith(">") and line.strip():
                body_start = i
                break
        body = "\n".join(lines[body_start:]).strip()
        _skill_body_cache[slug] = body
        return body
    except Exception:
        return None

# ============================================================
# MCP (Model Context Protocol) — stdio transport
# ============================================================

_mcp_servers = {}    # name -> {"process": Popen, "tools": [...], "lock": Lock}
_mcp_tools_cache = []  # flat list of OpenAI-format tool defs

def load_mcp_config():
    if not MCP_FILE.exists():
        return []
    try:
        with open(MCP_FILE, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        return cfg.get("servers", []) if isinstance(cfg, dict) else []
    except Exception:
        return []

def _mcp_send(proc, msg):
    """Send a JSON-RPC message to an MCP server."""
    data = json.dumps(msg) + "\n"
    proc.stdin.write(data)
    proc.stdin.flush()

def _mcp_recv(proc, timeout=5):
    """Receive a JSON-RPC response from an MCP server with real timeout."""
    import select
    try:
        if not select.select([proc.stdout], [], [], timeout)[0]:
            return None  # timeout
        line = proc.stdout.readline()
        if not line:
            return None
        return json.loads(line)
    except Exception:
        return None

def _mcp_call(proc, method, params=None, timeout=5):
    """Make a JSON-RPC call and get the response."""
    req_id = str(uuid.uuid4())
    msg = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
    _mcp_send(proc, msg)
    while True:
        resp = _mcp_recv(proc, timeout)
        if resp is None:
            return None
        if resp.get("id") == req_id:
            return resp
        # Notification — ignore

def connect_mcp_servers():
    """Connect to all configured MCP servers via stdio. Populates _mcp_servers and _mcp_tools_cache."""
    global _mcp_servers, _mcp_tools_cache
    # Shutdown existing
    for name, srv in list(_mcp_servers.items()):
        try: srv["process"].terminate()
        except Exception: pass
    _mcp_servers.clear()
    _mcp_tools_cache = []

    servers = load_mcp_config()
    for srv_cfg in servers:
        name = srv_cfg.get("name", "unnamed")
        command = srv_cfg.get("command", "")
        args = srv_cfg.get("args", [])
        env = os.environ.copy()
        env.update(srv_cfg.get("env", {}))
        if not command:
            continue
        try:
            proc = subprocess.Popen(
                [command] + args,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, env=env, bufsize=1,
            )
            # Initialize
            init_resp = _mcp_call(proc, "initialize", {"protocolVersion": "2024-11-05", "capabilities": {}}, timeout=10)
            if init_resp is None or "error" in init_resp:
                proc.terminate()
                continue
            # Send initialized notification
            _mcp_send(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})
            # List tools
            tools_resp = _mcp_call(proc, "tools/list", timeout=10)
            mcp_tools = []
            if tools_resp and "result" in tools_resp:
                for t in tools_resp["result"].get("tools", []):
                    tool_def = {
                        "type": "function",
                        "function": {
                            "name": f"mcp_{name}__{t['name']}",
                            "description": t.get("description", ""),
                            "parameters": t.get("inputSchema", {"type": "object", "properties": {}}),
                        },
                    }
                    mcp_tools.append(tool_def)
                    _mcp_tools_cache.append(tool_def)
            _mcp_servers[name] = {
                "process": proc,
                "tools": mcp_tools,
                "config": srv_cfg,
            }
        except FileNotFoundError:
            console.print(f"  [dim]MCP: command not found: {command}[/]")
        except Exception as e:
            console.print(f"  [dim]MCP: {name} connect failed: {e}[/]")

    # Register built-in tools (web_search, web_fetch — always available)
    _mcp_tools_cache.extend(BUILTIN_TOOL_DEFS)

def list_mcp_servers():
    return [{"name": n, "tools": len(s["tools"]), "command": s["config"].get("command", "")}
            for n, s in _mcp_servers.items()]

def get_mcp_tools():
    return _mcp_tools_cache

def call_mcp_tool(tool_name, arguments):
    """Call an MCP tool. Parses the mcp_<server>__<tool> name format."""
    # Built-in tools first
    if tool_name.startswith("mcp_builtin__"):
        tool_short = tool_name[len("mcp_builtin__"):]
        return _exec_builtin(tool_short, arguments), None

    if not tool_name.startswith("mcp_"):
        return None, "Not an MCP tool"
    rest = tool_name[4:]
    if "__" not in rest:
        return None, "Invalid MCP tool name format"
    server_name, tool_name_short = rest.split("__", 1)
    if server_name not in _mcp_servers:
        return None, f"MCP server '{server_name}' not connected"
    proc = _mcp_servers[server_name]["process"]
    resp = _mcp_call(proc, "tools/call", {"name": tool_name_short, "arguments": arguments}, timeout=30)
    if resp is None:
        return None, "No response from MCP server"
    if "error" in resp:
        return None, resp["error"].get("message", str(resp["error"]))
    content = resp.get("result", {}).get("content", [])
    # Extract text from content blocks
    texts = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text":
            texts.append(block.get("text", ""))
    return "\n".join(texts) if texts else json.dumps(content), None

# ============================================================
# Session management
# ============================================================

MAX_MESSAGES = 200  # 自动裁剪：只保留最近 N 条消息，防止内存/磁盘膨胀

def safe_name(name):
    """Sanitize session name. Allows '/' for topic grouping."""
    parts = name.replace("\\", "/").split("/")
    safe_parts = [re.sub(r'[<>:"|?*]', '_', p.strip()) for p in parts if p.strip()]
    return "/".join(safe_parts) if safe_parts else "default"

def session_dir(name):       return SESSIONS_DIR / safe_name(name)
def session_msgs_file(name): return session_dir(name) / "messages.json"
def session_imgs_dir(name):  return session_dir(name) / "images"

def _count_messages(name):
    """Fast message count using buffered reading — avoids loading entire file.
    Counts '\"role\"' occurrences; each message has exactly one role field."""
    f = session_msgs_file(name)
    if not f.exists():
        return 0
    try:
        count = 0
        with open(f, "r", encoding="utf-8", buffering=65536) as fh:
            while True:
                chunk = fh.read(65536)
                if not chunk:
                    break
                count += chunk.count('"role"')
        # Sanity: if file exists but count is zero, do a full parse
        if count == 0:
            with open(f, "r", encoding="utf-8") as fh:
                data = fh.read(128)
            if len(data) > 10:
                return len(json.loads(data))
        return count
    except Exception:
        return 0

def list_sessions():
    if not SESSIONS_DIR.exists(): return []
    result = []
    for d in SESSIONS_DIR.iterdir():
        if d.is_dir() and (d / "messages.json").exists():
            result.append((d.name, _count_messages(d.name)))
    return sorted(result)

def _walk_sessions(base_dir, prefix="", max_depth=4):
    """Iteratively walk sessions dir, returning a tree structure.
    max_depth caps recursion to prevent runaway traversal."""
    if not base_dir.exists():
        return []
    # Stack: (directory_path, prefix_string, depth, parent_items_ref)
    root_items = []
    stack = [(base_dir, prefix, 0, root_items)]
    while stack:
        cur_dir, cur_prefix, depth, parent_items = stack.pop()
        if depth >= max_depth:
            continue
        entries = sorted(cur_dir.iterdir())
        for entry in entries:
            if not entry.is_dir():
                continue
            rel = (cur_prefix + "/" + entry.name).lstrip("/") if cur_prefix else entry.name
            msgs_file = entry / "messages.json"
            if msgs_file.exists():
                node = {"name": rel, "count": _count_messages(rel), "type": "session"}
                parent_items.append(node)
                # This session dir may also contain child sessions
                stack.append((entry, rel, depth + 1, node.setdefault("children", [])))
            else:
                # Topic group — defer decision until children are known
                children = []
                stack.append((entry, rel, depth + 1, children))
                # Post-process: after children are collected, decide type
                # We use a placeholder approach: push children first, then resolve
                parent_items.append(children)  # will be replaced
    # Flatten placeholder lists into proper nodes
    def _resolve(items):
        resolved = []
        for item in items:
            if isinstance(item, list):
                # Placeholder children list
                resolved_children = _resolve(item)
                if resolved_children:
                    first = resolved_children[0]
                    resolved.append({
                        "name": first["name"].rsplit("/", 1)[0] if "/" in first["name"] else first["name"],
                        "count": sum(c["count"] for c in resolved_children),
                        "type": "topic",
                        "children": resolved_children,
                    })
            else:
                if "children" in item:
                    item["children"] = _resolve(item["children"])
                    if not item["children"]:
                        del item["children"]
                resolved.append(item)
        return resolved
    return _resolve(root_items)

def list_sessions_tree():
    return _walk_sessions(SESSIONS_DIR)

def load_session(name, max_messages=None):
    """Load session messages. If max_messages is set, only the last N are returned."""
    f = session_msgs_file(name)
    if not f.exists():
        return []
    try:
        with open(f, "r", encoding="utf-8") as fh:
            msgs = json.load(fh)
        if max_messages is not None and len(msgs) > max_messages:
            # Preserve system message at index 0
            if msgs and msgs[0]["role"] == "system":
                msgs = [msgs[0]] + msgs[-(max_messages - 1):]
            else:
                msgs = msgs[-max_messages:]
        return msgs
    except Exception:
        return []

def save_session(name, messages):
    """Save session messages, auto-trimming to MAX_MESSAGES.
    System messages at position 0 are always preserved."""
    if len(messages) > MAX_MESSAGES:
        # Preserve system message at index 0, trim oldest non-system
        keep = MAX_MESSAGES
        if messages and messages[0]["role"] == "system":
            system_msg = messages[0]
            messages = [system_msg] + messages[-(keep - 1):]
        else:
            messages = messages[-keep:]
    d = session_dir(name)
    d.mkdir(parents=True, exist_ok=True)
    with open(session_msgs_file(name), "w", encoding="utf-8") as f:
        json.dump(messages, f, indent=2, ensure_ascii=False)

def new_session(name):
    d = session_dir(name)
    if not d.exists():
        d.mkdir(parents=True, exist_ok=True)
        session_imgs_dir(name).mkdir(parents=True, exist_ok=True)
        save_session(name, [])
        return []
    return load_session(name)

# ============================================================
# Image handling
# ============================================================

def download_image(url, session_name, index):
    img_dir = session_imgs_dir(session_name)
    img_dir.mkdir(parents=True, exist_ok=True)
    ext = ".png"
    fname = url.split("?")[0].split("/")[-1]
    if "." in fname: ext = os.path.splitext(fname)[1] or ".png"
    filepath = img_dir / f"{index:04d}{ext}"
    try:
        urlretrieve(url, filepath)
        return str(filepath)
    except Exception: return url

def save_base64_image(b64_data, session_name, index):
    img_dir = session_imgs_dir(session_name)
    img_dir.mkdir(parents=True, exist_ok=True)
    filepath = img_dir / f"{index:04d}.png"
    with open(filepath, "wb") as f: f.write(base64.b64decode(b64_data))
    return str(filepath)

def extract_and_save_images(content, session_name, img_counter):
    saved = []
    for m in re.finditer(r'!\[.*?\]\((https?://[^\s\)]+)\)', content):
        url = m.group(1)
        if any(url.lower().endswith(e) for e in ('.png','.jpg','.jpeg','.gif','.webp','.bmp')):
            local = download_image(url, session_name, img_counter)
            saved.append((url, local, img_counter)); img_counter += 1
    for m in re.finditer(r'data:image/\w+;base64,([A-Za-z0-9+/=]+)', content):
        local = save_base64_image(m.group(1), session_name, img_counter)
        saved.append((m.group(0), local, img_counter)); img_counter += 1
    result = content
    for orig, local, _ in saved: result = result.replace(orig, local)
    return result, img_counter

def get_next_image_index(session_name):
    img_dir = session_imgs_dir(session_name)
    if not img_dir.exists(): return 1
    max_idx = 0
    for f in img_dir.iterdir():
        try: max_idx = max(max_idx, int(f.stem))
        except ValueError: pass
    return max_idx + 1

# ============================================================
# Models
# ============================================================

_models_cache = {"data": None, "ts": 0, "ttl": 60}

def fetch_models(client, force=False):
    """Fetch models from a Provider. For OpenAI and Ollama, uses native models.list().
    For Claude/Gemini, returns a static curated list since no models API exists."""
    now = datetime.now().timestamp()
    if not force and _models_cache["data"] is not None and (now - _models_cache["ts"]) < _models_cache["ttl"]:
        return _models_cache["data"]

    try:
        # Try native models.list() if available (OpenAI/Ollama)
        openai_client = None
        from providers.openai_provider import OpenAIProvider
        if isinstance(client, OpenAIProvider):
            openai_client = client._client
        if openai_client:
            resp = openai_client.models.list()
            data = sorted(m.id for m in resp.data)
        else:
            # Curated list for providers without models API
            provider_name = client.name if hasattr(client, 'name') else "unknown"
            curated = {
                "claude": ["claude-opus-4-8", "claude-sonnet-4-6", "claude-haiku-4-5",
                            "claude-3.5-sonnet", "claude-3.5-haiku"],
                "gemini": ["gemini-2.5-pro", "gemini-2.5-flash",
                            "gemini-2.0-flash", "gemini-1.5-pro"],
            }
            data = curated.get(provider_name, ["unknown"])
        _models_cache["data"] = data
        _models_cache["ts"] = now
        return data
    except Exception as e:
        console.print(f"  [red]Failed to fetch models: {e}[/]")
        return None

# ============================================================
# Display helpers
# ============================================================

def print_banner(config, active_source):
    """Stylish banner with Rule separators."""
    base_url = config.get("base_url", "")
    model = config.get("model", "")
    session_name = config.get("current_session", "default")
    provider = config.get("provider", "openai")

    console.print()
    console.print(Rule(style="bold cyan"))
    console.print()
    title = Text(" ChatGPT CLI ", style="bold white on cyan")
    console.print(title, justify="center")
    console.print()

    rows = [("Provider", f"[bold cyan]{provider}[/]"),
            ("Endpoint", base_url or "[red]Not set[/]"),
            ("Model   ", model or "[yellow]use /models to select[/]"),
            ("Session ", session_name)]
    if active_source != "auto": rows.append(("Source  ", active_source))

    for label, value in rows:
        console.print(f"  [dim]{label}[/] {value}")
    console.print()
    console.print(Rule(style="dim"))

STATUS_LINE = " [dim]/models[/] list  [dim]/model openai:gpt-4o,claude:sonnet,gemini:pro,ollama:llama3[/] switch  [dim]/gui[/] web  [dim]/preset[/] agent  [dim]/skill[/] activate  [dim]/math[/] calc  [dim]/mcp[/] tools  [dim]/help[/] more"

def show_history_preview(messages):
    non_system = [m for m in messages if m["role"] != "system"]
    if not non_system: return
    recent = non_system[-4:]
    lines = []
    for m in recent:
        if m["role"] == "user":
            lines.append(f"  [bold bright_green]You [/] {m['content'][:100].strip()}")
        else:
            lines.append(f"  [bold bright_cyan]GPT [/] {m['content'][:120].strip()}")
    console.print(Panel("\n".join(lines), title="Recent", border_style="dim", padding=(0, 1)))
    console.print()

# ============================================================
# Response handling (chat + image generation)
# ============================================================

def is_image_model(model):
    """Check if model is a DALL-E style image generation model."""
    return bool(model and re.match(r'.*(dall-e|image|imagen|flux|stable.?diffusion|midjourney|sdxl).*', model, re.I))


def _get_openai_client(client):
    """Extract raw OpenAI SDK client from Provider for image generation."""
    from providers.openai_provider import OpenAIProvider
    if isinstance(client, OpenAIProvider):
        return client._client
    # Fallback: create a new OpenAI client from config
    config = load_config()
    return OpenAI(api_key=config.get("api_key", "") or "not-needed",
                   base_url=config.get("base_url", "https://api.openai.com/v1"))


def handle_image_gen(client, model, prompt, session_name, img_counter):
    """DALL-E / image generation API. Returns (display_text, saved_images, new_counter)."""
    console.print()
    spinner = Spinner("dots", text="[dim]Generating image...[/]")
    live = Live(spinner, console=console, refresh_per_second=10)
    live.start()

    try:
        size = "1024x1024"
        if any(s in prompt.lower() for s in ["portrait", "vertical", "竖", "9:16"]):
            size = "1024x1792"
        elif any(s in prompt.lower() for s in ["landscape", "horizontal", "横", "16:9"]):
            size = "1792x1024"

        raw_client = _get_openai_client(client)
        resp = raw_client.images.generate(model=model, prompt=prompt, n=1, size=size)
        live.stop()

        images = []
        for i, img in enumerate(resp.data):
            if img.url:
                local = download_image(img.url, session_name, img_counter + i)
                images.append(local)
            elif img.b64_json:
                local = save_base64_image(img.b64_json, session_name, img_counter + i)
                images.append(local)

        if images:
            console.print()
            for impath in images:
                console.print(f"  [bold bright_cyan]Image >[/] [underline]{impath}[/]")
            console.print()
            console.print(Rule(style="dim"))
            console.print()
            return "\n".join(f"![generated image]({p})" for p in images), img_counter + len(images)

        return "[Image generation returned no data]", img_counter

    except Exception as e:
        live.stop()
        console.print(f"\n  [red]Image generation error: {e}[/]")
        return None, img_counter


def stream_chat_response(client, model, messages, session_name, img_counter):
    """Streaming chat + handle inline images in response.
    `client` is now a Provider instance."""
    console.print()
    full = ""
    buffer = ""
    spinner = Spinner("dots", text="[dim]Thinking...[/]")
    started = False
    live = None
    inline_images = []

    # Convert dict messages to ChatMessage for Provider interface
    provider_msgs = [
        ChatMessage(role=m["role"], content=m["content"])
        if isinstance(m.get("content"), str) else
        ChatMessage(role=m["role"], content=str(m.get("content", "")))
        for m in messages
    ]

    try:
        live = Live(spinner, console=console, refresh_per_second=10, transient=False)
        live.start()
        for text in client.chat_stream(provider_msgs, model=model):
            full += text; buffer += text
            if not started:
                live.stop()
                console.print("  [bold bright_cyan]GPT >[/]", end=" ")
                started = True
            if "\n" in buffer:
                lines = buffer.split("\n")
                for line in lines[:-1]:
                    console.print(Markdown(line))
                buffer = lines[-1]

        if buffer:
            console.print(Markdown(buffer))

    except Exception as e:
        if live and live.is_started:
            live.stop()
        console.print(f"\n  [red]Error: {e}[/]")
        return None, img_counter
    finally:
        if live and live.is_started:
            live.stop()

    # Merge inline image paths into the response text
    if inline_images:
        if full:
            full += "\n\n" + "\n".join(f"![generated]({p})" for p in inline_images)
        else:
            full = "\n".join(f"![generated]({p})" for p in inline_images)

    console.print()
    console.print(Rule(style="dim"))
    console.print()
    return full, img_counter


def handle_response(client, model, messages, last_user_msg, session_name, img_counter):
    """
    Dispatch to the right handler based on model type.
    Returns (display_text_or_None, new_img_counter).
    """
    if is_image_model(model):
        return handle_image_gen(client, model, last_user_msg, session_name, img_counter)
    else:
        # Try MCP tool calling if tools are available
        mcp_tools = get_mcp_tools()
        if mcp_tools and not is_image_model(model):
            return chat_with_tools(client, model, messages, session_name, img_counter)
        return stream_chat_response(client, model, messages, session_name, img_counter)


def chat_with_tools(client, model, messages, session_name, img_counter):
    """Non-streaming chat with MCP tool calling loop.
    `client` is a Provider instance. Falls back to OpenAI native client for tool calls."""
    console.print()
    spinner = Spinner("dots", text="[dim]Thinking...[/]")
    live = Live(spinner, console=console, refresh_per_second=10)
    live.start()

    tools = get_mcp_tools()

    # For tool calling, use Provider.chat() for the first round
    provider_msgs = [
        ChatMessage(role=m["role"], content=m["content"])
        if isinstance(m.get("content"), str) else
        ChatMessage(role=m["role"], content=str(m.get("content", "")))
        for m in messages
    ]

    try:
        resp = client.chat(provider_msgs, model=model)
        live.stop()
        content = resp.content
        console.print("  [bold bright_cyan]GPT >[/]", end=" ")
        console.print(Markdown(content))
        console.print()
        console.print(Rule(style="dim"))
        console.print()
        return content, img_counter

    except Exception as e:
        live.stop()
        console.print(f"\n  [red]Error: {e}[/]")
        return None, img_counter

# ============================================================
# Source picker (shared between startup and /source command)
# ============================================================

def pick_source(sources, active_source):
    """Show source list and let user pick. Returns (new_config, new_active_source)."""
    console.print()
    console.print("  [bold yellow]Available config sources:[/]")
    for i, (name, cfg) in enumerate(sources, 1):
        url = cfg.get("base_url", "[not set]")
        key_info = (cfg.get("api_key", "") or "")[:10] + "***" if cfg.get("api_key") else "none"
        mark = " [dim]<<<[/]" if (name == active_source or (active_source == "auto" and i == len(sources))) else ""
        console.print(f"  [cyan]{i}[/]  {name:<20} {url:<40} key={key_info}{mark}")
    console.print()
    console.print("  [dim]Enter number to select, 0 for default (env > setting > config), Enter to cancel[/]")

    try:
        choice = Prompt.ask("  [bold]Pick source[/]", default="")
        if not choice.strip(): return None, active_source
        idx = int(choice) - 1
        if idx == -1:
            return load_config(), "auto"
        if 0 <= idx < len(sources):
            name, _ = sources[idx]
            src_map = {"~/.chatgpt_cli": "config", "setting.json": "setting", "env": "env"}
            key = src_map.get(name)
            cfg = load_config(active_source=key) if key else load_config()
            return cfg, name
    except (ValueError, EOFError, KeyboardInterrupt):
        pass
    return None, active_source

# ============================================================
# Build client
# ============================================================

def build_client(config):
    """Build a Provider instance from config. Falls back to OpenAI-compatible."""
    provider_name = config.get("provider", "openai")
    base_url = config.get("base_url", "")
    api_key = config.get("api_key", "")
    try:
        return get_provider(provider_name, api_key=api_key, base_url=base_url)
    except ValueError as e:
        console.print(f"  [red]{e}[/]")
        return None

# ============================================================
# Main
# ============================================================

def main():
    config = load_config()
    base_url = config.get("base_url", "")
    api_key = config.get("api_key", "")
    model = config.get("model", "")
    session_name = config.get("current_session", "default")
    active_source = "auto"

    SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    if not session_dir(session_name).exists():
        new_session(session_name)

    client = build_client(config)
    messages = load_session(session_name, max_messages=50)
    img_counter = get_next_image_index(session_name)
    cached_models = []

    # Startup: offer source selection if multiple
    sources = collect_sources()
    if len(sources) > 1:
        new_config, new_src = pick_source(sources, active_source)
        if new_config is not None:
            config = new_config
            base_url = config.get("base_url", "")
            api_key = config.get("api_key", "")
            model = config.get("model", "")
            reset_provider()
            client = build_client(config)
            active_source = new_src

    print_banner(config, active_source)
    console.print(STATUS_LINE)
    console.print()

    # Auto-connect MCP servers
    try:
        connect_mcp_servers()
        mcp_count = len(list_mcp_servers())
        if mcp_count:
            console.print(f"  [dim]MCP: {mcp_count} server(s) connected[/]")
    except Exception:
        pass

    if not base_url:
        console.print("  [yellow]Configure first: /set base_url <url>[/]")
    elif messages:
        show_history_preview(messages)

    try:
        while True:
            try:
                user_input = Prompt.ask("  [bold bright_green]You >[/]")
            except (EOFError, KeyboardInterrupt):
                console.print("\n  [dim]Bye![/]")
                break

            user_input = user_input.strip()
            if not user_input: continue

            # ==================== Commands ====================
            if user_input.startswith("/"):
                parts = user_input.split(maxsplit=1)
                cmd = parts[0].lower()
                arg = parts[1] if len(parts) > 1 else ""

                if cmd in ("/exit", "/quit", "/q"):
                    save_session(session_name, messages)
                    config["current_session"] = session_name
                    save_config(config)
                    console.print("  [dim]Bye![/]")
                    break

                elif cmd == "/new":
                    name = arg or datetime.now().strftime("%Y%m%d_%H%M%S")
                    save_session(session_name, messages)
                    session_name = safe_name(name)
                    messages = new_session(session_name) or []
                    img_counter = 1
                    config["current_session"] = session_name
                    save_config(config)
                    console.print(f"  [green]+[/] New session: [bold]{session_name}[/]")

                elif cmd == "/sessions":
                    sessions = list_sessions()
                    if sessions:
                        console.print()
                        t = Table(box=box.ROUNDED, border_style="dim", show_header=True, header_style="bold")
                        t.add_column("#", style="dim", width=4)
                        t.add_column("Name", style="yellow")
                        t.add_column("Msgs", justify="right", style="dim")
                        for i, (s, count) in enumerate(sessions, 1):
                            mark = f"[cyan]{i}[/]" if s == session_name else str(i)
                            name = f"[bold]{s}[/]" if s == session_name else s
                            t.add_row(mark, name, str(count))
                        console.print(t)
                    else:
                        console.print("  [dim]No sessions[/]")

                elif cmd == "/switch":
                    if not arg:
                        console.print("  [dim]Usage: /switch <name>[/]")
                        continue
                    target = safe_name(arg)
                    if not session_dir(target).exists():
                        console.print(f"  [red]Session '{target}' not found[/]")
                        continue
                    save_session(session_name, messages)
                    session_name = target
                    messages = load_session(session_name)
                    img_counter = get_next_image_index(session_name)
                    config["current_session"] = session_name
                    save_config(config)
                    console.print(f"  [green]>[/] Switched to: [bold]{session_name}[/]")

                elif cmd == "/models":
                    if not client:
                        console.print("  [red]Set API endpoint first[/]")
                        continue
                    with console.status("  [dim]Fetching models...[/]"):
                        cached_models = fetch_models(client) or []
                    if cached_models:
                        console.print()
                        t = Table(box=box.ROUNDED, border_style="dim", show_header=True, header_style="bold")
                        t.add_column("#", style="dim", width=4)
                        t.add_column("Model", style="yellow")
                        for i, m in enumerate(cached_models, 1):
                            mark = f"[cyan]{i}[/]" if m == model else str(i)
                            name = f"[bold bright_cyan]{m}[/]" if m == model else m
                            t.add_row(mark, name)
                        console.print(t)
                        console.print("  [dim]Pick with [cyan]/model <#>[/] or [cyan]/model <name>[/][/]")

                elif cmd == "/model":
                    if not arg:
                        console.print(f"  [dim]Current: [bold]{config.get('provider','openai')}:{model or '?'}[/]  Usage: /model [provider:]model[/]")
                        continue
                    # Parse provider:model
                    if ":" in arg:
                        prov_name, model_name = arg.split(":", 1)
                        if prov_name in PROVIDER_REGISTRY:
                            config["provider"] = prov_name
                            config["model"] = model_name
                            reset_provider()
                            client = build_client(config)
                            cached_models = []
                            console.print(f"  [green]>[/] [{prov_name}] [bold]{model_name}[/]")
                        else:
                            console.print(f"  [red]Unknown provider: {prov_name}[/]  Options: {list(PROVIDER_REGISTRY)}")
                            continue
                    else:
                        # Just model name — keep current provider
                        model = arg
                        config["model"] = model
                        console.print(f"  [green]>[/] Model: [bold]{model}[/]")
                    save_config(config)

                elif cmd == "/clear":
                    messages = []
                    save_session(session_name, [])
                    img_counter = 1
                    console.print("  [green]+[/] Session cleared")

                elif cmd == "/presets":
                    presets = load_presets()
                    console.print()
                    t = Table(box=box.ROUNDED, border_style="dim", show_header=True, header_style="bold")
                    t.add_column("#", style="dim", width=4)
                    t.add_column("Name", style="yellow")
                    t.add_column("Description", style="white")
                    active_name = config.get("active_preset", "Default")
                    for i, p in enumerate(presets, 1):
                        mark = f"[cyan]{i}[/]" if p["name"] == active_name else str(i)
                        name = f"[bold]{p['name']}[/]" if p["name"] == active_name else p["name"]
                        t.add_row(mark, name, p.get("description", ""))
                    console.print(t)
                    console.print("  [dim]/preset <name|#>  [dim]/preset-new <name> <prompt>  [dim]/preset-del <name>[/]")

                elif cmd == "/preset":
                    if not arg:
                        console.print("  [dim]Usage: /preset <name or #>[/]")
                        continue
                    presets = load_presets()
                    try:
                        idx = int(arg) - 1
                        if 0 <= idx < len(presets):
                            arg = presets[idx]["name"]
                    except ValueError:
                        pass
                    found = next((p for p in presets if p["name"] == arg), None)
                    if not found:
                        console.print(f"  [red]Preset not found: {arg}[/]")
                        continue
                    config["active_preset"] = found["name"]
                    save_config(config)
                    sp = found.get("system_prompt", "")
                    console.print(f"  [green]>[/] Preset: [bold]{found['name']}[/]")
                    if sp: console.print(f"  [dim]{sp[:120]}[/]")
                    # Rebuild messages with system prompt
                    if sp:
                        msgs = [m for m in messages if m["role"] != "system"]
                        msgs.insert(0, {"role": "system", "content": sp})
                        messages = msgs
                        save_session(session_name, messages)

                elif cmd == "/preset-new":
                    pk = arg.split(maxsplit=1)
                    name = pk[0].strip() if pk else ""
                    prompt = pk[1].strip() if len(pk) > 1 else ""
                    if not name:
                        console.print("  [dim]Usage: /preset-new <name> <system prompt>[/]")
                        continue
                    presets = load_presets()
                    if any(p["name"] == name for p in presets):
                        console.print(f"  [red]Preset '{name}' already exists[/]")
                        continue
                    presets.append({"name": name, "description": prompt[:60] + ("..." if len(prompt) > 60 else ""), "system_prompt": prompt})
                    save_presets(presets)
                    console.print(f"  [green]+[/] Preset created: [bold]{name}[/]")

                elif cmd == "/preset-del":
                    if not arg:
                        console.print("  [dim]Usage: /preset-del <name>[/]")
                        continue
                    presets = load_presets()
                    new_list = [p for p in presets if p["name"] != arg]
                    if len(new_list) == len(presets):
                        console.print(f"  [red]Preset not found: {arg}[/]")
                        continue
                    save_presets(new_list)
                    if config.get("active_preset") == arg:
                        config["active_preset"] = "Default"
                        save_config(config)
                    console.print(f"  [green]-[/] Preset deleted: [bold]{arg}[/]")

                elif cmd == "/export":
                    fmt = arg.lower() if arg else "md"
                    if fmt not in ("md", "json"):
                        console.print("  [dim]Usage: /export [md|json][/]")
                        continue
                    export_dir = PROJECT_DIR / "exports"
                    export_dir.mkdir(exist_ok=True)
                    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
                    non_system = [m for m in messages if m["role"] != "system"]
                    if fmt == "json":
                        out = export_dir / f"{session_name}_{ts}.json"
                        with open(out, "w", encoding="utf-8") as f:
                            json.dump(non_system, f, indent=2, ensure_ascii=False)
                    else:
                        out = export_dir / f"{session_name}_{ts}.md"
                        lines = [f"# {session_name}", f"", f"_Exported: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}_", "", "---", ""]
                        for m in non_system:
                            role_label = "**You**" if m["role"] == "user" else "**ChatGPT**"
                            lines.append(f"### {role_label}")
                            lines.append("")
                            lines.append(m.get("content", ""))
                            lines.append("")
                            lines.append("---")
                            lines.append("")
                        with open(out, "w", encoding="utf-8") as f:
                            f.write("\n".join(lines))
                    console.print(f"  [green]+[/] Exported: [bold]{out}[/]")

                elif cmd == "/math":
                    if not arg:
                        console.print("  [dim]Usage: /math <expression>  (e.g. /math sqrt(3^2 + 4^2))[/]")
                        continue
                    result = format_math_result(arg)
                    console.print(f"  [bold cyan]{arg}[/] = [bold green]{result}[/]")

                elif cmd == "/math-verify":
                    val = arg.lower() if arg else ""
                    if val in ("on", "1", "true", "yes"):
                        config["math_verify"] = True
                        save_config(config)
                        console.print("  [green]+[/] Math auto-verify: [bold]ON[/]")
                    elif val in ("off", "0", "false", "no"):
                        config["math_verify"] = False
                        save_config(config)
                        console.print("  [green]+[/] Math auto-verify: [bold]OFF[/]")
                    else:
                        status = "ON" if config.get("math_verify", True) else "OFF"
                        console.print(f"  Math auto-verify: [bold]{status}[/]  Use /math-verify on|off")

                elif cmd == "/search":
                    if not arg:
                        console.print("  [dim]Usage: /search <query>[/]")
                        continue
                    if not client or not model:
                        console.print("  [yellow]Configure API first[/]")
                        continue
                    console.print(f"  [dim]Searching: {arg}[/]")
                    # Build messages forcing web_search tool use
                    preset = get_active_preset(config)
                    sp = preset.get("system_prompt", "")
                    search_sp = (
                        sp + "\n\n"
                        "You have access to a web_search tool. "
                        "ALWAYS use web_search for current information. "
                        "After searching summarize results and cite sources."
                    ).strip()
                    search_msgs = [
                        {"role": "system", "content": search_sp},
                        {"role": "user", "content": (
                            f"Search the web for: {arg}\n\n"
                            "Use web_search to find current info, then summarize."
                        )},
                    ]
                    full, img_counter = chat_with_tools(
                        client, model, search_msgs, session_name, img_counter)
                    if full is not None:
                        full, img_counter = extract_and_save_images(full, session_name, img_counter)
                        messages.append({"role": "user", "content": f"/search {arg}"})
                        messages.append({"role": "assistant", "content": full})
                        save_session(session_name, messages)

                elif cmd == "/skills":
                    _ensure_builtin_skills()
                    skills = list_skills()
                    if not skills:
                        console.print("  [dim]No skills found[/]")
                        continue
                    console.print()
                    t = Table(box=box.ROUNDED, border_style="dim", show_header=True, header_style="bold")
                    t.add_column("#", style="dim", width=4)
                    t.add_column("Skill", style="yellow")
                    t.add_column("Description", style="white")
                    active_skill = config.get("active_skill", "")
                    for i, s in enumerate(skills, 1):
                        mark = f"[cyan]{i}[/]" if s["slug"] == active_skill else str(i)
                        name_disp = f"[bold]{s['name']}[/]" if s["slug"] == active_skill else s["name"]
                        t.add_row(mark, name_disp, s.get("description", ""))
                    console.print(t)
                    console.print("  [dim]/skill <name|#>  [dim]Skill content is prepended to system prompt[/]")

                elif cmd == "/skill":
                    if not arg:
                        console.print("  [dim]Usage: /skill <name or #>[/]")
                        continue
                    skills = list_skills()
                    try:
                        idx = int(arg) - 1
                        if 0 <= idx < len(skills):
                            arg = skills[idx]["slug"]
                    except ValueError:
                        pass
                    found = next((s for s in skills if s["slug"] == arg or s["name"].lower() == arg.lower()), None)
                    if not found:
                        # Try "none" / "off" to deactivate
                        if arg.lower() in ("none", "off", "default"):
                            config["active_skill"] = ""
                            save_config(config)
                            console.print("  [green]>[/] Skill deactivated")
                            continue
                        console.print(f"  [red]Skill not found: {arg}[/]")
                        continue
                    body = load_skill_body(found["slug"])
                    if body is None:
                        console.print(f"  [red]Failed to load skill: {found['slug']}[/]")
                        continue
                    config["active_skill"] = found["slug"]
                    save_config(config)
                    console.print(f"  [green]>[/] Skill: [bold]{found['name']}[/]")
                    console.print(f"  [dim]{found.get('description', '')}[/]")

                elif cmd == "/mcp":
                    sub = arg.lower() if arg else "list"
                    if sub in ("reload", "connect"):
                        console.print("  [dim]Connecting to MCP servers...[/]")
                        connect_mcp_servers()
                        servers = list_mcp_servers()
                        if servers:
                            console.print(f"  [green]+[/] Connected to {len(servers)} server(s)")
                            for s in servers:
                                console.print(f"    [bold]{s['name']}[/]: {s['tools']} tools  ({s['command']})")
                        else:
                            console.print("  [dim]No MCP servers configured or all failed to connect[/]")
                    else:
                        servers = list_mcp_servers()
                        if servers:
                            console.print()
                            for s in servers:
                                console.print(f"  [bold cyan]{s['name']}[/] → {s['command']}  [{s['tools']} tools]")
                        else:
                            console.print("  [dim]No MCP servers connected. Configure ~/.chatgpt_cli/mcp.json then /mcp reload[/]")

                elif cmd == "/source":
                    sources = collect_sources()
                    if not sources:
                        console.print("  [dim]No config sources found[/]")
                        continue
                    new_config, new_src = pick_source(sources, active_source)
                    if new_config is not None:
                        config = new_config
                        base_url = config.get("base_url", "")
                        api_key = config.get("api_key", "")
                        model = config.get("model", "")
                        reset_provider()
                        client = build_client(config)
                        cached_models = []
                        active_source = new_src
                        console.print(f"  [green]>[/] Source: [bold]{active_source}[/]  {base_url}  model={model or '?'}")

                elif cmd == "/set":
                    if not arg:
                        provider = config.get("provider", "openai")
                        t = Table(box=box.ROUNDED, border_style="dim")
                        t.add_column("Key", style="yellow")
                        t.add_column("Value", style="white")
                        t.add_row("provider", f"[bold cyan]{provider}[/]")
                        t.add_row("api_key", api_key[:10] + "***" if api_key else "[red]not set[/]")
                        t.add_row("base_url", base_url or "[red]not set[/]")
                        t.add_row("model", model or "[red]not set[/]")
                        t.add_row("session", session_name)
                        console.print(t)
                        console.print("  [dim]Usage: /set <key> <value>  (keys: provider, api_key, base_url, model)[/]")
                        continue
                    pk = arg.split(maxsplit=1)
                    key, val = pk[0].lower(), pk[1] if len(pk) > 1 else ""
                    if key not in ("api_key", "base_url", "model", "provider"):
                        console.print(f"  [red]Unknown key: {key}[/]  Valid: provider, api_key, base_url, model")
                        continue
                    if not val:
                        console.print(f"  [red]Usage: /set {key} <value>[/]")
                        continue
                    if key == "provider":
                        if val not in PROVIDER_REGISTRY:
                            console.print(f"  [red]Unknown provider: {val}[/]  Options: {list(PROVIDER_REGISTRY)}")
                            continue
                        config["provider"] = val
                        save_config(config)
                        reset_provider()
                        client = build_client(config)
                        console.print(f"  [green]+[/] provider = [bold cyan]{val}[/]")
                        if not config.get("model") or config.get("model") == "":
                            config["model"] = default_model(val)
                            model = config["model"]
                            console.print(f"  [dim]Default model: {model}[/]")
                        cached_models = []
                        continue
                    config[key] = val
                    save_config(config)
                    if key == "api_key": val_display = val[:8] + "***"
                    else: val_display = val
                    console.print(f"  [green]+[/] {key} = [bold]{val_display}[/]")
                    if key in ("base_url", "api_key"):
                        base_url = config.get("base_url", "")
                        api_key = config.get("api_key", "")
                        reset_provider()
                        client = build_client(config)
                        cached_models = []
                    elif key == "model":
                        model = val

                elif cmd == "/gui":
                    save_session(session_name, messages)
                    config["current_session"] = session_name
                    save_config(config)
                    console.print("  [cyan]Launching web GUI...[/]")
                    gui_script = PROJECT_DIR / "chatgpt_gui.py"
                    if not gui_script.exists():
                        console.print("  [red]chatgpt_gui.py not found[/]")
                        continue
                    try:
                        subprocess.Popen(
                            [sys.executable, str(gui_script)],
                            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
                        )
                        console.print("  [green]✓[/] Web GUI → [bold cyan]http://127.0.0.1:5000[/]")
                        console.print("  [dim]CLI still active — type /exit when done[/]")
                    except Exception as e:
                        console.print(f"  [red]Failed to launch GUI: {e}[/]")

                elif cmd == "/help":
                    console.print()
                    t = Table(box=box.ROUNDED, border_style="cyan", show_header=True, header_style="bold cyan")
                    t.add_column("Command", style="yellow", width=22)
                    t.add_column("Description", style="white")
                    t.add_row("/models", "List available models from API")
                    t.add_row("/model <provider:model>", "Switch provider and/or model (e.g. claude:sonnet)")
                    t.add_row("/gui", "Launch web GUI (Flask server)")
                    t.add_row("/presets", "List agent presets")
                    t.add_row("/preset <name|#>", "Switch active preset")
                    t.add_row("/preset-new <n> <p>", "Create a new preset")
                    t.add_row("/preset-del <name>", "Delete a preset")
                    t.add_row("/math <expr>", "Evaluate math expression")
                    t.add_row("/math-verify [on|off]", "Toggle math auto-verification")
                    t.add_row("/search <query>", "Web search via DuckDuckGo")
                    t.add_row("/skills", "List available skills")
                    t.add_row("/skill <name>", "Activate a skill")
                    t.add_row("/mcp [reload]", "Manage MCP tool servers")
                    t.add_row("/source", "View and switch config source")
                    t.add_row("/set <key> <value>", "Set provider/api_key/base_url/model")
                    t.add_row("/new [name]", "Create new session")
                    t.add_row("/sessions", "List all sessions")
                    t.add_row("/switch <name>", "Switch to another session")
                    t.add_row("/clear", "Clear current session")
                    t.add_row("/export [md|json]", "Export current session")
                    t.add_row("/exit, /q", "Quit")
                    console.print(t)
                    console.print()

                else:
                    console.print(f"  [red]Unknown: {cmd}[/]  Use [cyan]/help[/]")

                continue

            # ==================== Chat ====================
            if not client or not model:
                console.print("  [yellow]Configure first. Example: /set model gpt-4o[/]")
                continue

            # Ensure system prompt from active preset + skill is present
            preset = get_active_preset(config)
            sp = preset.get("system_prompt", "")
            # Inject active skill
            active_skill = config.get("active_skill", "")
            if active_skill:
                skill_body = load_skill_body(active_skill)
                if skill_body:
                    sp = (sp + "\n\n" + skill_body).strip()
            if sp:
                msgs = [m for m in messages if m["role"] != "system"]
                msgs.insert(0, {"role": "system", "content": sp})
                if msgs != messages:
                    messages = msgs
                    save_session(session_name, messages)
            messages.append({"role": "user", "content": user_input})
            full, img_counter = handle_response(client, model, messages, user_input, session_name, img_counter)

            if full is not None:
                full, img_counter = extract_and_save_images(full, session_name, img_counter)
                # Auto math verification
                if config.get("math_verify", True) and not is_image_model(model):
                    corrections = verify_math_in_response(full)
                    if corrections:
                        console.print()
                        for c in corrections:
                            console.print(f"  [yellow]{c}[/]")
                        # Append corrections to saved message
                        correction_note = "\n\n---\n**Math verification:**\n" + "\n".join(f"- {c}" for c in corrections)
                        full += correction_note
                messages.append({"role": "assistant", "content": full})
                save_session(session_name, messages)
            else:
                messages.pop()

    except KeyboardInterrupt:
        console.print("\n  [dim]Bye![/]")

    save_session(session_name, messages)
    config["current_session"] = session_name
    save_config(config)

if __name__ == "__main__":
    main()
