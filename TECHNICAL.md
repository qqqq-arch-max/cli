# Technical Notes

## Architecture

```
main()
├── load_config()          → 多源配置合并
├── collect_sources()      → 检测所有配置来源
├── pick_source()          → 交互式来源选择
├── print_banner()         → Rule + Text 渲染头部
├── build_client()         → 创建 OpenAI 客户端
├── [chat loop]
│   ├── /models             → client.models.list()
│   ├── /model <#>          → 数字 → cached_models 查名
│   ├── /source             → pick_source() 切换
│   ├── /set                → config dict 更新 → save_config()
│   └── [message]
│       ├── is_image_model? → handle_image_gen()
│       └── else            → stream_chat_response()
│           ├── delta.content → 文本累积
│           ├── delta.content (list) → 内嵌图片处理
│           └── Markdown 按段落渲染
├── extract_and_save_images() → URL/base64 → 本地文件
└── save_session() / save_config() → 持久化
```

## Config Priority

三层配置合并，通过 `dict.update()` 实现级联覆盖：

```
load_config():
  1. ~/.chatgpt_cli/config.json   ← /set 命令写入
  2. ./setting.json               ← 用户手动维护
  3. 环境变量                      ← 系统级
     (OPENAI_API_KEY, OPENAI_BASE_URL, OPENAI_MODEL)

load_config(active_source="setting"):
  → 仅从 setting.json 读取，忽略其他来源
```

`collect_sources()` 收集所有已存在来源，`pick_source()` 展示编号列表并调用 `load_config(active_source=key)` 强制指定来源。

## Streaming Implementation

`stream_chat_response()` 流式读取的核心问题：**Markdown 必须按完整行渲染**。

```
缓冲策略:
  buffer = ""                          # 累积未含换行的文本
  for chunk in stream:
      buffer += text
      if "\n" in buffer:               # 完整行出现
          lines = buffer.split("\n")
          for line in lines[:-1]:      # 渲染已完成的段落
              console.print(Markdown(line))
          buffer = lines[-1]           # 保留不完整的尾部
  if buffer:
      console.print(Markdown(buffer))  # 渲染尾部
```

这样代码块 ` ``` `、表格、列表等跨行结构能正确渲染，不会出现"行切在中间导致 rich 解析失败"。

启动过渡：先用 `Live(spinner)` 占位，收到第一个有效 chunk 时 `live.stop()` 切换到内容输出。

## Image Model Dispatch

`handle_response()` 通过正则匹配模型名决定路由：

| 匹配 `is_image_model()` | 路由 | API |
|------------------------|------|-----|
| model 含 `dall-e/image/imagen/flux/stable-diffusion/midjourney/sdxl` | `handle_image_gen()` | `client.images.generate()` |
| 其他 | `stream_chat_response()` | `client.chat.completions.create(stream=True)` |

**DALL-E 路径**：从用户消息提取 prompt → `images.generate()` → 响应包含 `.url` 或 `.b64_json` → 下载/解码保存到 `sessions/<name>/images/` → 对话中记录 `![generated](本地路径)`。

**聊天内嵌图片路径**：GPT-4o 等模型流式响应中，`delta.content` 可能是 list（非 str），遍历检测 `type == "image_url"` 的 block，提取 base64 保存。文本和图片路径最终合并为完整响应字符串。

## Session Persistence

```
~/.chatgpt_cli/sessions/<name>/
├── messages.json    ← JSON array, 最近 100 条裁剪
└── images/          ← 图片按 0001.png 序号保存
    ├── 0001.png
    └── 0002.png
```

- 切会话: `save_session(old)` → 切换 → `load_session(new)`
- 图片计数器: `get_next_image_index()` 扫描 images/ 目录取 max+1
- 退出: `save_session()` + `save_config()` 保存当前会话名

## Terminal UI with Rich

| 元素 | Rich 组件 | 说明 |
|------|----------|------|
| 标题栏 | `Rule` + `Text` | 上下分割线 + 白字青底居中标题 |
| 表格 | `Table(box=ROUNDED)` | 模型列表、会话列表、帮助 |
| 输入 | `Prompt.ask()` | 支持编辑历史 |
| 流式 | `Live` + `Spinner` | 旋转等待动画 → 内容切换 |
| 消息分隔 | `Rule(style="dim")` | GPT 回复后加分隔线 |
| Markdown | `Markdown()` | 代码块/表格/列表自动渲染 |

## Image URL/Base64 Extraction

`extract_and_save_images()` 使用两个正则：

```
Markdown 图片: !\[.*?\]\((https?://[^\s\)]+)\)
Base64 Data URI: data:image/\w+;base64,([A-Za-z0-9+/=]+)
```

匹配后下载/解码到 images/ 目录，原始文本中替换为本地路径。
