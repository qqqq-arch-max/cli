# ChatGPT CLI

兼容 OpenAI 格式 API 的终端聊天客户端，支持中转站、会话管理、生图模型。

## 安装

```bash
pip install openai rich
python chatgpt_cli.py
```

## 配置

### 方式一：setting.json（推荐）

在项目目录创建 `setting.json`，支持两种格式：

**纯文本（三行）：**
```
https://your-api.com/v1
sk-your-api-key
gpt-4o
```

**JSON：**
```json
{"base_url": "https://your-api.com/v1", "api_key": "sk-xxx", "model": "gpt-4o"}
```

### 方式二：环境变量

```
OPENAI_BASE_URL=https://your-api.com/v1
OPENAI_API_KEY=sk-xxx
OPENAI_MODEL=gpt-4o
```

### 方式三：对话内配置

启动后在对话中 `/set` 逐项配置，自动保存到 `~/.chatgpt_cli/config.json`。

### 多配置切换

同时存在多个配置来源时会提示选择，或随时用 `/source` 切换。

## 命令

| 命令 | 说明 |
|------|------|
| `/models` | 拉取 API 可用模型列表 |
| `/model <名称或编号>` | 切换模型，支持编号 `/model 3` |
| `/source` | 查看和切换配置来源 |
| `/set <项> <值>` | 配置 api_key / base_url / model |
| `/new [名称]` | 创建新会话 |
| `/sessions` | 列出所有会话 |
| `/switch <名称>` | 切换到指定会话 |
| `/clear` | 清空当前会话 |
| `/exit`, `/q` | 退出 |

## 生图模型

所有符合 OpenAI 格式的 API 通用。

切换为生图模型后自动走 `/v1/images/generations`：

```
/model dall-e-3
一只橘猫在太空站里敲代码
```

图片保存到 `sessions/<会话名>/images/`，对话中记录本地路径。

## 目录结构

```
项目/
├── chatgpt_cli.py        # 主程序
├── setting.json           # 本地配置（可选）
└── README.md

数据目录 ~/.chatgpt_cli/
├── config.json            # /set 保存的配置
└── sessions/
    └── <会话名>/
        ├── messages.json  # 对话历史
        └── images/        # 生图输出
```

## 支持的 API

任何实现 OpenAI `/v1` 格式的 API：

- OpenAI / DeepSeek / 通义千问 / 智谱
- 各类 API 中转站
- Ollama 本地（`http://localhost:11434/v1`）
- vLLM 自部署
