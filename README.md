# 运维监控 Agent

一个可本地配置、热加载的轻量监控服务。第一阶段不接入钉钉，先完成：

- HTTP、TCP 端口、进程、日志和系统资源监控
- 告警去重、恢复事件和本地事件留档
- 兼容 OpenAI Chat Completions 格式的大模型分析
- 钉钉机器人基础告警、恢复通知和 AI 分析补充消息
- 企业微信智能机器人群聊主动推送
- 仅监听本机的 Web 控制台，可编辑配置、立即刷新和立即检查
- 配置文件变更自动热加载，无需重启监控进程

## 快速开始

要求 Python 3.11 或更高版本。

```powershell
cd D:\code\运维agent项目
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item config.example.json config.json
python -m ops_agent --config config.json
```

浏览器打开 <http://127.0.0.1:8765>。控制台每 5 秒刷新一次，可直接编辑 JSON 配置并点击“保存并热加载”。

也可以直接修改 `config.json`，Agent 会在几秒内自动加载。`dashboard.host` 和 `dashboard.port` 属于启动参数，修改后需要重启；其余监控配置可热加载。

## 大模型配置

默认关闭大模型分析。先设置环境变量，不要把密钥写进配置或 Git：

```powershell
$env:LLM_API_KEY = "你的密钥"
```

然后在 `config.json` 中将 `llm.enabled` 改为 `true`，并按供应商修改 `base_url` 和 `model`。配置中的 `api_key_env` 是环境变量名称，不是密钥本身。

当大模型不可用时，基础监控和本地告警仍然正常工作。

## 钉钉通知配置

Webhook 和加签密钥只通过环境变量提供，不写入配置文件：

```powershell
$env:DINGTALK_WEBHOOK_URL = "钉钉群机器人的 Webhook"
$env:DINGTALK_WEBHOOK_SECRET = "SEC 开头的加签密钥"
```

然后将 `notifications.dingtalk.enabled` 改为 `true`。Agent 发现进程退出时会先发送基础告警；大模型分析完成后再发送分析补充。模型不可用不会阻断基础告警。

第一阶段只负责监控、分析和通知，不会自动修改代码、提交或部署。

### 企业微信智能机器人主动推送

Bot ID/Secret 模式使用企业微信官方 WebSocket 长连接 SDK。由于企业微信主动群发需要先取得群聊 `chatid`，项目带有一个只监听本机的桥接服务。凭证只从环境变量读取，不写入仓库：

```powershell
$env:WECOM_BOT_ID = Read-Host "粘贴 Bot ID"
$env:WECOM_BOT_SECRET = Read-Host "粘贴 Secret"
npm install
npm run start:wecom
```

首次启动后，在目标群里 `@机器人` 发送“绑定监控群”。桥接服务会把该群的会话 ID 保存在 `data/wecom-target.json`，并在群里回复绑定成功。之后监控 Agent 只需要调用本机 API，机器人便会主动把告警发到这个群。

把 `config.json` 中的 `notifications.wecom.enabled` 改为 `true`。默认桥接地址是 `http://127.0.0.1:8786/notify`，Agent 的配置热加载后立即生效。

手工验证主动推送：

```powershell
$body = @{
  title = "NewsMES 运维监控 API 测试"
  markdown = "### NewsMES 运维监控`n`n主动推送测试成功。"
} | ConvertTo-Json
Invoke-RestMethod `
  -Uri "http://127.0.0.1:8786/notify" `
  -Method Post `
  -ContentType "application/json; charset=utf-8" `
  -Body ([Text.Encoding]::UTF8.GetBytes($body))
```

如需给本地 API 加一层保护，同时为桥接服务和监控 Agent 设置 `WECOM_BRIDGE_TOKEN` 环境变量。桥接服务默认只监听 `127.0.0.1`，不要直接开放到公网。

`npm run test:wecom` 仍保留为一次性收发诊断工具，只用于排查认证或回调问题，不是正式告警通道。

## 配置检查类型

- `http`：检测网页或健康检查接口的状态码和响应时间。
- `tcp`：检测主机端口是否可连接。
- `process`：按进程名和命令行关键字查找进程。
- `log`：增量读取日志并匹配正则表达式，支持日志轮转。
- `system`：检测 CPU、内存和磁盘使用率。

示例都在 `config.example.json` 中。首次部署时建议先将目标检查项的 `enabled` 改成 `true`，确认误报率后再调整阈值。

## 本地数据

- `data/incidents.jsonl`：告警及大模型分析记录。
- `logs/agent.log`：Agent 自身运行日志。

这些运行数据默认不会提交到 Git。

## 测试

```powershell
python -m unittest discover -s tests -v
```
