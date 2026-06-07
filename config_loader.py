#!/usr/bin/env python3
"""
共享配置加载模块。
所有脚本统一使用此模块解析 setting.json / 环境变量 / config.json。
"""

import json
import os
from pathlib import Path

# 约定：所有路径以本文件所在目录为项目根
PROJECT_DIR = Path(__file__).resolve().parent
PROJECT_SETTING = PROJECT_DIR / "setting.json"
CONFIG_DIR = Path.home() / ".chatgpt_cli"
CONFIG_FILE = CONFIG_DIR / "config.json"


def parse_setting_text(raw_text: str) -> dict:
    """解析 setting.json 内容：优先 JSON，失败则按纯文本 3 行处理。"""
    raw = raw_text.strip()
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    # 纯文本格式：每行一个值
    lines = [l.strip() for l in raw.split("\n") if l.strip()]
    result = {}
    if len(lines) >= 1:
        result["base_url"] = lines[0]
    if len(lines) >= 2:
        result["api_key"] = lines[1]
    if len(lines) >= 3:
        result["model"] = lines[2]
    return result


def load_setting_file(filepath: Path) -> dict:
    """从路径加载 setting.json，返回 dict。"""
    if not filepath.exists():
        return {}
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            return parse_setting_text(f.read())
    except (OSError, UnicodeDecodeError):
        return {}


def load_env_config() -> dict:
    """从环境变量加载配置。"""
    cfg = {}
    for key, env in [
        ("api_key", "OPENAI_API_KEY"),
        ("base_url", "OPENAI_BASE_URL"),
        ("model", "OPENAI_MODEL"),
    ]:
        val = os.environ.get(env)
        if val:
            cfg[key] = val
    return cfg


def load_config_json() -> dict:
    """从 ~/.chatgpt_cli/config.json 加载配置。"""
    if not CONFIG_FILE.exists():
        return {}
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}


def load_merged_config(*, active_source: str = None) -> dict:
    """
    合并所有配置来源。
    优先级（后者覆盖前者）：
      1. config.json
      2. setting.json
      3. 环境变量
    若指定 active_source，则仅从该来源加载。
    """
    if active_source == "env":
        return load_env_config()
    if active_source == "setting":
        return load_setting_file(PROJECT_SETTING)
    if active_source == "config":
        return load_config_json()

    config = {}
    config.update(load_config_json())
    config.update(load_setting_file(PROJECT_SETTING))
    config.update(load_env_config())
    return config


def collect_sources() -> list:
    """收集所有已存在的配置来源，返回 [(name, cfg), ...]"""
    sources = []
    if CONFIG_FILE.exists():
        try:
            data = load_config_json()
            filtered = {k: v for k, v in data.items() if k in ("base_url", "api_key", "model")}
            if filtered:
                sources.append(("~/.chatgpt_cli", filtered))
        except Exception:
            pass
    if PROJECT_SETTING.exists():
        try:
            data = load_setting_file(PROJECT_SETTING)
            filtered = {k: v for k, v in data.items() if k in ("base_url", "api_key", "model")}
            if filtered:
                sources.append(("setting.json", filtered))
        except Exception:
            pass
    env_cfg = load_env_config()
    if env_cfg:
        sources.append(("env", env_cfg))
    return sources
