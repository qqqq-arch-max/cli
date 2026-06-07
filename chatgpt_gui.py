#!/usr/bin/env python3
"""ChatGPT GUI — Flask web interface for chatgpt-cli."""

import sys, os, io, re, base64, json as _json
from pathlib import Path
from datetime import datetime

# Ensure project root on path so we can import chatgpt_cli
sys.path.insert(0, str(Path(__file__).resolve().parent))

from flask import Flask, render_template, request, jsonify, Response, send_from_directory
import chatgpt_cli as cli

app = Flask(__name__)


# ── Cached client ─────────────────────────────────────────

_client_cache = {"client": None, "config_hash": None}

def _get_client():
    """Return (client, config), caching the client across requests.
    Rebuilds only when base_url or api_key changes."""
    config = cli.load_config()
    key = (config.get("base_url", ""), config.get("api_key", ""))
    if _client_cache["config_hash"] != key:
        _client_cache["client"] = cli.build_client(config)
        _client_cache["config_hash"] = key
    return _client_cache["client"], config

def _invalidate_client_cache():
    _client_cache["config_hash"] = None


# ── Pages ────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html")


# ── Config API ───────────────────────────────────────────

@app.route("/api/config", methods=["GET"])
def api_config_get():
    sources = cli.collect_sources()
    config = cli.load_config()
    raw_key = config.get("api_key", "") or ""
    return jsonify({
        "base_url": config.get("base_url", ""),
        "api_key": raw_key[:12] + "***" if raw_key else "",
        "model": config.get("model", ""),
        "sources": [{"name": name, "url": cfg.get("base_url", "")} for name, cfg in sources],
        "active_source": "auto",
    })


@app.route("/api/config", methods=["POST"])
def api_config_set():
    data = request.get_json()
    key = data.get("key")
    value = data.get("value")
    if key not in ("api_key", "base_url", "model"):
        return jsonify({"error": f"invalid key: {key}"}), 400
    config = cli.load_config()
    config[key] = value
    cli.save_config(config)
    _invalidate_client_cache()
    return jsonify({"ok": True, "key": key})


@app.route("/api/config/source", methods=["POST"])
def api_config_source():
    data = request.get_json()
    source = data.get("source", "auto")
    if source == "auto":
        config = cli.load_config()
    else:
        src_map = {"env": "env", "setting": "setting", "config": "config"}
        config = cli.load_config(active_source=src_map.get(source))
    _invalidate_client_cache()
    raw_key = config.get("api_key", "") or ""
    return jsonify({
        "base_url": config.get("base_url", ""),
        "api_key": raw_key[:12] + "***" if raw_key else "",
        "model": config.get("model", ""),
    })


# ── Session API ──────────────────────────────────────────

@app.route("/api/sessions", methods=["GET"])
def api_sessions_list():
    tree = cli.list_sessions_tree()
    return jsonify(tree)


@app.route("/api/sessions", methods=["POST"])
def api_sessions_create():
    data = request.get_json() or {}
    name = data.get("name", "").strip()
    if not name:
        from datetime import datetime
        name = datetime.now().strftime("%Y%m%d_%H%M%S")
    name = cli.safe_name(name)
    cli.new_session(name)
    return jsonify({"name": name, "count": 0})


@app.route("/api/sessions/<name>", methods=["DELETE"])
def api_sessions_delete(name):
    import shutil
    d = cli.session_dir(cli.safe_name(name))
    if d.exists():
        shutil.rmtree(d)
    return jsonify({"ok": True})


@app.route("/api/sessions/<name>/messages", methods=["GET"])
def api_sessions_messages(name):
    msgs = cli.load_session(cli.safe_name(name))
    for m in msgs:
        m.setdefault("time", "")
    return jsonify(msgs)


# ── Model API ────────────────────────────────────────────

@app.route("/api/models", methods=["GET"])
def api_models_list():
    client, _ = _get_client()
    if not client:
        return jsonify({"error": "No API configured"}), 400
    models = cli.fetch_models(client)
    if models is None:
        return jsonify({"error": "Failed to fetch models"}), 500
    config = cli.load_config()
    current = config.get("model", "")
    return jsonify({"models": models, "current": current})


@app.route("/api/model", methods=["POST"])
def api_model_switch():
    data = request.get_json()
    model = data.get("model", "")
    if not model:
        return jsonify({"error": "model required"}), 400
    config = cli.load_config()
    config["model"] = model
    cli.save_config(config)
    _invalidate_client_cache()
    return jsonify({"model": model, "is_image": cli.is_image_model(model)})


# ── Chat (SSE) ───────────────────────────────────────────

@app.route("/api/chat", methods=["POST"])
def api_chat():
    data = request.get_json()
    session_name = cli.safe_name(data.get("session", "default"))
    message = data.get("message", "").strip()
    images = data.get("images", [])  # list of base64 data URIs
    if not message and not images:
        return jsonify({"error": "message required"}), 400

    config = cli.load_config()
    model = data.get("model") or config.get("model", "")
    client, _ = _get_client()
    if not client or not model:
        return jsonify({"error": "Not configured"}), 400

    # Build user content: text-only or multimodal
    if images:
        content_parts = []
        if message:
            content_parts.append({"type": "text", "text": message})
        for img in images:
            content_parts.append({"type": "image_url", "image_url": {"url": img}})
        user_content = content_parts
        display_content = message + (" [图片]" * len(images)) if message else "[图片]" * len(images)
    else:
        user_content = message
        display_content = message

    messages = cli.load_session(session_name)
    messages.append({"role": "user", "content": user_content})

    def generate():
        try:
            if cli.is_image_model(model):
                img_counter = cli.get_next_image_index(session_name)
                # Patch Rich console to suppress terminal output
                from rich.console import Console as RichConsole
                _orig = cli.console
                cli.console = RichConsole(file=io.StringIO(), force_terminal=False)
                try:
                    display_text, new_counter = cli.handle_image_gen(
                        client, model, message, session_name, img_counter)
                finally:
                    cli.console = _orig
                if display_text:
                    messages.append({"role": "assistant", "content": display_text})
                    cli.save_session(session_name, messages)
                    yield f"data: {_json.dumps({'type': 'done', 'full_text': display_text})}\n\n"
                else:
                    yield f"data: {_json.dumps({'type': 'error', 'message': 'Image generation failed'})}\n\n"
            else:
                stream = client.chat.completions.create(
                    model=model, messages=messages, max_tokens=4096,
                    temperature=0.7, stream=True,
                )
                full_text = ""
                for chunk in stream:
                    if chunk.choices and chunk.choices[0].delta.content:
                        text = chunk.choices[0].delta.content
                        if isinstance(text, list):
                            # GPT-4o inline images — collect paths
                            for part in text:
                                if isinstance(part, dict) and part.get("type") == "image_url":
                                    url = part.get("image_url", {}).get("url", "")
                                    if url.startswith("data:"):
                                        b64_match = re.search(r'base64,([A-Za-z0-9+/=]+)', url)
                                        if b64_match:
                                            local = cli.save_base64_image(
                                                b64_match.group(1), session_name, img_counter)
                                            img_counter += 1
                                            full_text += f"\n![generated]({local})\n"
                        else:
                            full_text += text
                            yield f"data: {_json.dumps({'type': 'token', 'text': text})}\n\n"
                messages.append({"role": "assistant", "content": full_text})
                cli.save_session(session_name, messages)
                yield f"data: {_json.dumps({'type': 'done'})}\n\n"
        except Exception as e:
            if messages and messages[-1]["role"] == "user":
                messages.pop()
            yield f"data: {_json.dumps({'type': 'error', 'message': str(e)})}\n\n"

    return Response(generate(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ── Preset API ───────────────────────────────────────────

@app.route("/api/presets", methods=["GET"])
def api_presets_list():
    presets = cli.load_presets()
    config = cli.load_config()
    active = config.get("active_preset", "Default")
    return jsonify({"presets": presets, "active": active})


@app.route("/api/preset", methods=["POST"])
def api_preset_switch():
    data = request.get_json()
    name = data.get("name", "")
    if not name:
        return jsonify({"error": "name required"}), 400
    presets = cli.load_presets()
    found = next((p for p in presets if p["name"] == name), None)
    if not found:
        return jsonify({"error": f"preset not found: {name}"}), 404
    config = cli.load_config()
    config["active_preset"] = name
    cli.save_config(config)
    return jsonify({"preset": found})


@app.route("/api/presets", methods=["POST"])
def api_presets_create():
    data = request.get_json()
    name = data.get("name", "").strip()
    prompt = data.get("system_prompt", "").strip()
    if not name:
        return jsonify({"error": "name required"}), 400
    presets = cli.load_presets()
    if any(p["name"] == name for p in presets):
        return jsonify({"error": f"preset '{name}' already exists"}), 409
    desc = prompt[:60] + ("..." if len(prompt) > 60 else "")
    presets.append({"name": name, "description": desc, "system_prompt": prompt})
    cli.save_presets(presets)
    return jsonify({"ok": True, "name": name})


@app.route("/api/presets/<name>", methods=["DELETE"])
def api_presets_delete(name):
    presets = cli.load_presets()
    new_list = [p for p in presets if p["name"] != name]
    if len(new_list) == len(presets):
        return jsonify({"error": "not found"}), 404
    cli.save_presets(new_list)
    config = cli.load_config()
    if config.get("active_preset") == name:
        config["active_preset"] = "Default"
        cli.save_config(config)
    return jsonify({"ok": True})


# ── Export API ───────────────────────────────────────────

@app.route("/api/export/<session>", methods=["GET"])
def api_export(session):
    import io
    fmt = request.args.get("format", "md")
    name = cli.safe_name(session)
    msgs = cli.load_session(name)
    non_system = [m for m in msgs if m["role"] != "system"]
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    if fmt == "json":
        content = json.dumps(non_system, indent=2, ensure_ascii=False)
        filename = f"{name}_{ts}.json"
        mimetype = "application/json"
    else:
        lines = [f"# {name}", "", f"_Exported: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}_", "", "---", ""]
        for m in non_system:
            role_label = "**You**" if m["role"] == "user" else "**ChatGPT**"
            lines.append(f"### {role_label}")
            lines.append("")
            lines.append(m.get("content", ""))
            lines.append("")
            lines.append("---")
            lines.append("")
        content = "\n".join(lines)
        filename = f"{name}_{ts}.md"
        mimetype = "text/markdown"
    from flask import make_response
    resp = make_response(content)
    resp.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    resp.headers["Content-Type"] = f"{mimetype}; charset=utf-8"
    return resp


# ── Chat Edit ────────────────────────────────────────────

@app.route("/api/chat/edit", methods=["POST"])
def api_chat_edit():
    data = request.get_json()
    session_name = cli.safe_name(data.get("session", "default"))
    index = data.get("index", -1)
    new_content = data.get("content", "").strip()
    messages = cli.load_session(session_name)
    if index < 0 or index >= len(messages):
        return jsonify({"error": "index out of range"}), 400
    if messages[index]["role"] != "user":
        return jsonify({"error": "can only edit user messages"}), 400
    messages = messages[:index]
    messages.append({"role": "user", "content": new_content})
    cli.save_session(session_name, messages)
    return jsonify({"ok": True, "index": index, "count": len(messages)})


# ── Math API ─────────────────────────────────────────────

@app.route("/api/math", methods=["POST"])
def api_math_eval():
    data = request.get_json()
    expr = data.get("expression", "").strip()
    if not expr:
        return jsonify({"error": "expression required"}), 400
    result = cli.format_math_result(expr)
    return jsonify({"expression": expr, "result": result})


# ── Skills API ───────────────────────────────────────────

@app.route("/api/skills", methods=["GET"])
def api_skills_list():
    skills = cli.list_skills()
    config = cli.load_config()
    active = config.get("active_skill", "")
    return jsonify({"skills": skills, "active": active})


@app.route("/api/skill", methods=["POST"])
def api_skill_activate():
    data = request.get_json()
    slug = data.get("slug", "")
    if not slug:
        return jsonify({"error": "slug required"}), 400
    body = cli.load_skill_body(slug)
    if body is None:
        return jsonify({"error": f"skill not found: {slug}"}), 404
    config = cli.load_config()
    config["active_skill"] = slug
    cli.save_config(config)
    return jsonify({"slug": slug, "body": body[:200]})


# ── MCP API ──────────────────────────────────────────────

@app.route("/api/mcp", methods=["GET"])
def api_mcp_list():
    servers = cli.list_mcp_servers()
    return jsonify({"servers": servers, "tool_count": len(cli.get_mcp_tools())})


@app.route("/api/mcp/reload", methods=["POST"])
def api_mcp_reload():
    cli.connect_mcp_servers()
    servers = cli.list_mcp_servers()
    return jsonify({"servers": servers, "tool_count": len(cli.get_mcp_tools())})


# ── Image Serving ────────────────────────────────────────

@app.route("/api/images/<session>/<filename>")
def api_images_serve(session, filename):
    img_dir = cli.session_imgs_dir(cli.safe_name(session))
    return send_from_directory(str(img_dir), filename)


# ── Main ─────────────────────────────────────────────────

if __name__ == "__main__":
    import webbrowser, threading
    def _open():
        webbrowser.open("http://127.0.0.1:5000")
    threading.Timer(1.0, _open).start()
    print("ChatGPT GUI → http://127.0.0.1:5000")
    app.run(host="127.0.0.1", port=5000, debug=False)
