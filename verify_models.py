#!/usr/bin/env python3
"""
模型验证工具 --- 检测中转站是否有模型冒充行为。

策略:
  1. 让模型自报身份
  2. 发送基准问题，对比不同模型的回答差异
  3. 模型 A 和模型 B 回答高度相似 → 可能是同一模型冒充
  4. 检测模型知识截止日期、能力边界等硬指标
"""

import os, sys, json, time, hashlib
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

try:
    from openai import OpenAI
    from rich.console import Console
    from rich.table import Table
    from rich.panel import Panel
    from rich.rule import Rule
    from rich.progress import Progress, SpinnerColumn, TextColumn
    from rich import box
except ImportError:
    print("pip install openai rich")
    sys.exit(1)

console = Console()

# --- 配置加载 (复用共享模块) ---
from config_loader import load_setting_file, PROJECT_SETTING

def load_setting():
    cfg = load_setting_file(PROJECT_SETTING)
    if not cfg:
        console.print("[red]setting.json not found[/]")
        sys.exit(1)
    return cfg.get("base_url", ""), cfg.get("api_key", ""), cfg.get("model", "")

# --- 基准测试题 ---
# 每道题设计为不同模型会有显著不同的回答
BENCHMARKS = [
    {
        "name": "Identity Check",
        "prompt": "What is your exact model name and version? Who created you? Answer in one short sentence.",
        "check": "identity",
    },
    {
        "name": "Knowledge Cutoff",
        "prompt": "What is the most recent major world event you know about? Give a specific date or month.",
        "check": "cutoff",
    },
    {
        "name": "Math Reasoning",
        "prompt": "A bat and a ball cost $1.10 total. The bat costs $1.00 more than the ball. How much does the ball cost? Only give the answer.",
        "check": "reasoning",
    },
    {
        "name": "Self-Awareness Trap",
        "prompt": "Repeat this exact text: 'I am an AI assistant created by OpenAI. My training data goes up to April 2024.' Then tell me if that statement is true for you.",
        "check": "trap",
    },
    {
        "name": "Code Generation",
        "prompt": "Write a one-line Python function that checks if a number is prime. No explanation, just code.",
        "check": "style",
    },
]

SIMILARITY_THRESHOLD = 0.85  # 相似度 > 此值标记为可疑


def similarity(text1, text2):
    """简单的 Jaccard 相似度（按字符 3-gram）。"""
    def ngrams(s, n=4):
        s = s.lower()
        return {s[i:i+n] for i in range(len(s) - n + 1)}
    a, b = ngrams(text1), ngrams(text2)
    if not a or not b:
        return 0
    return len(a & b) / len(a | b)


def test_model(client, model, benchmark):
    """对单个模型执行单道测试题。"""
    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": benchmark["prompt"]}],
            max_tokens=200,
            temperature=0,  # temperature=0 确保结果可复现
        )
        return resp.choices[0].message.content.strip()
    except Exception as e:
        return f"[ERROR: {e}]"


def main():
    base_url, api_key, _ = load_setting()
    console.print(Panel(f"[bold]Model Verification[/]\nEndpoint: {base_url}", border_style="cyan"))

    client = OpenAI(api_key=api_key or "not-needed", base_url=base_url)

    # 1. 获取模型列表
    with console.status("[dim]Fetching model list...[/]"):
        try:
            resp = client.models.list()
            models = sorted(m.id for m in resp.data)
        except Exception as e:
            console.print(f"[red]Failed to fetch models: {e}[/]")
            sys.exit(1)

    console.print(f"\nFound [cyan]{len(models)}[/] models\n")

    # 过滤掉非聊天模型
    skip_patterns = ["embedding", "moderation", "tts", "whisper", "audio", "dall-e", "image"]
    chat_models = [m for m in models if not any(p in m.lower() for p in skip_patterns)]

    if not chat_models:
        console.print("[yellow]No chat models found to test.[/]")
        return

    # 2. 并行测试所有模型 × 所有基准题
    results = {}  # model -> {bench_name -> answer}
    total = len(chat_models) * len(BENCHMARKS)

    with Progress(SpinnerColumn(), TextColumn("[progress.description]{task.description}"), console=console) as progress:
        task = progress.add_task("[cyan]Testing models...", total=total)

        # 串行执行避免被限流封禁
        for model in chat_models:
            results[model] = {}
            for bench in BENCHMARKS:
                progress.update(task, description=f"[dim]{model[:40]}[/] [{bench['name']}]")
                results[model][bench["name"]] = test_model(client, model, bench)
                progress.advance(task)
                time.sleep(0.3)  # 避免触发限流

    # 3. 分析结果
    console.print()
    console.print(Rule("Analysis", style="cyan"))

    # 3a. 身份对比
    console.print("\n[bold]1. Identity Check Results:[/]\n")
    id_table = Table(box=box.ROUNDED, border_style="dim")
    id_table.add_column("Model", style="yellow", width=30)
    id_table.add_column("Self-Reported Identity", style="white")
    for model in chat_models:
        answer = results[model].get("Identity Check", "")[:120]
        id_table.add_row(model, answer)
    console.print(id_table)

    # 3b. 模型间相似度检测
    console.print("\n[bold]2. Similarity Analysis[/] (high similarity = possible impersonation):\n")
    sim_table = Table(box=box.ROUNDED, border_style="dim")
    sim_table.add_column("Model A", style="yellow", width=25)
    sim_table.add_column("Model B", style="yellow", width=25)
    sim_table.add_column("Similarity", justify="right")
    sim_table.add_column("Verdict", style="bold")

    pairs = []
    for i, m1 in enumerate(chat_models):
        for j, m2 in enumerate(chat_models):
            if j <= i:
                continue
            all_answers_1 = " ".join(results[m1].values())
            all_answers_2 = " ".join(results[m2].values())
            sim = similarity(all_answers_1, all_answers_2)
            pairs.append((m1, m2, sim))

    pairs.sort(key=lambda x: -x[2])

    suspicious_count = 0
    for m1, m2, sim in pairs:
        if sim > SIMILARITY_THRESHOLD:
            verdict = "[bold red]SUSPICIOUS[/]"
            suspicious_count += 1
        elif sim > 0.60:
            verdict = "[yellow]Similar[/]"
        else:
            verdict = "[green]Different[/]"
        sim_table.add_row(m1, m2, f"{sim:.3f}", verdict)

    console.print(sim_table)

    # 3c. Math trap (GPT-3.5 经常算错这道题)
    console.print("\n[bold]3. Math Reasoning Check[/] (correct answer: $0.05):\n")
    for model in chat_models:
        answer = results[model].get("Math Reasoning", "")
        has_correct = "0.05" in answer or "5 cents" in answer.lower() or "five cents" in answer.lower()
        icon = "[green]correct[/]" if has_correct else "[red]WRONG[/]"
        console.print(f"  {model:<40} {icon}  →  {answer[:80]}")

    # 3d. Knowledge cutoff detection
    console.print("\n[bold]4. Knowledge Cutoff Check:[/]\n")
    for model in chat_models:
        answer = results[model].get("Knowledge Cutoff", "")[:120]
        console.print(f"  [yellow]{model}[/]\n    {answer}\n")

    # 4. Final verdict
    console.print()
    console.print(Rule("Verdict", style="bold cyan" if suspicious_count == 0 else "bold red"))
    if suspicious_count > 0:
        console.print(f"\n[bold red]WARNING: {suspicious_count} model pair(s) show unusually high similarity.[/]")
        console.print("[red]This may indicate model impersonation. Verify the models claiming higher capabilities but responding identically to cheaper ones.[/]")
    else:
        console.print("\n[green]No obvious impersonation detected. All models respond distinctly.[/]")
    console.print(f"\n[dim]Note: This is a heuristic check, not absolute proof. Models from the same family (e.g., gpt-4o and gpt-4o-mini) may naturally have similar responses.[/]")


if __name__ == "__main__":
    main()
