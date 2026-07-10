# 月度学术文献推荐助手

这是一个本地优先的月度学术文献推荐工具，适合个人研究使用。

它会根据你在 `config.json` 中配置的研究主题，调用 OpenAlex API 检索近期论文，筛选 UTD24 / FT50 期刊中的相关文献，生成本地 JSON 月报，并通过你自己的邮箱 SMTP 发送邮件。

## 功能

- 按主题和关键词检索文献
- 筛选 UTD24 / FT50 期刊
- 支持最近 30 / 60 / 90 天或固定日期范围
- 自动生成邮件月报
- 支持 Windows 每月定时运行
- 本地保存数据，避免提交密钥和本地数据

## 文件说明

- `fetch.py`：主程序，负责抓取、筛选、排序、保存和发邮件。
- `config.json`：配置主题、关键词、搜索范围、期刊清单和邮件数量。
- `run_monthly_digest.example.ps1`：运行脚本模板，复制后填写自己的密钥和邮箱配置。
- `install_monthly_task.ps1`：Windows 定时任务安装脚本。
- `.secrets.example.ps1`：可选的密钥模板。
- `.gitignore`：屏蔽密钥、日志、缓存和本地数据。

## 快速开始

复制运行脚本模板：

```powershell
Copy-Item .\run_monthly_digest.example.ps1 .\run_monthly_digest.ps1
```

编辑 `run_monthly_digest.ps1`，填写自己的配置：

```powershell
$env:OPENALEX_API_KEY = "你的 OpenAlex API Key"
$env:ACADEMIC_CONTACT_EMAIL = "你的联系邮箱"
$env:REPORT_TO_EMAIL = "收件邮箱"

$env:SMTP_HOST = "smtp.example.com"
$env:SMTP_PORT = "587"
$env:SMTP_USERNAME = "发件邮箱或用户名"
$env:SMTP_PASSWORD = "SMTP 应用专用密码或授权码"
$env:SMTP_FROM = "发件邮箱"
$env:SMTP_SSL = "false"
```

注意：`run_monthly_digest.ps1` 已经被 `.gitignore` 忽略，不要提交到 GitHub。

## 修改关键词

编辑 `config.json` 中的 `topics`：

```json
{
  "name": "Supply Chain Resilience",
  "keywords": ["supply chain resilience", "disruption", "recovery", "risk"]
}
```

想增加主题，就在 `topics` 数组中新增一个对象。  
想删除主题，就删除对应对象。

## 修改搜索范围

编辑 `config.json` 中的 `search`：

```json
"search": {
  "collection_mode": "journal_first",
  "from_publication_date": "last_month",
  "sort": "relevance_score:desc",
  "max_results": 500,
  "page_size": 200,
  "max_pages_per_topic": 20,
  "max_no_new_target_pages": 5
}
```

`collection_mode` 支持：

- `journal_first`：默认模式。先逐本扫描 UTD24 / FT50 期刊，再按主题打分，更全面但更慢。
- `keyword_first`：先按关键词搜索，再筛选目标期刊，更快但更容易漏文献。

`from_publication_date` 支持：

- `last_month` 或 `last_30_days`
- `last_60_days`
- `last_90_days`
- 固定日期，例如 `2024-01-01`

## 手动运行

```powershell
.\run_monthly_digest.ps1
```

运行结果会保存到 `data/` 目录。`data/` 已经被 `.gitignore` 忽略。

## 作为 MCP Server 运行

安装 MCP 依赖：

```powershell
pip install -r requirements.txt
```

启动 MCP Server：

```powershell
python mcp_server.py
```

当前暴露的工具包括：

- `list_topics`
- `add_topic`
- `remove_topic`
- `get_search_config`
- `update_search_config`
- `run_monthly_digest`
- `list_issues`
- `preview_latest_digest`

如果你想让支持 MCP 的 AI 客户端帮你查看主题、修改配置、运行月报或预览本地结果，就用这个模式。

## 安装每月自动任务

```powershell
.\install_monthly_task.ps1
```

默认每月 1 日 09:00 运行。

也可以自定义：

```powershell
.\install_monthly_task.ps1 -DayOfMonth 1 -RunTime "09:00"
```

## 安全提醒

- 不要提交 `run_monthly_digest.ps1`
- 不要提交 `.secrets.ps1`
- 不要提交 `data/`
- 不要提交 API Key、邮箱授权码或日志
- QQ 邮箱、Gmail 等通常需要“SMTP 授权码”或“应用专用密码”，不是登录密码

## 常见问题

### 为什么邮件里只有几篇？

通常不是邮件截断，而是严格筛选后只命中了这些 UTD24 / FT50 文章。`config.json` 中：

```json
"top_n": "all"
```

表示发送所有命中文献。

### 为什么日期集中在某几天？

期刊文章在 OpenAlex 中可能使用统一上线日期或期刊发布日期。当前默认排序是：

```json
"sort": "relevance_score:desc"
```

会优先返回相关度更高的文章，而不是单纯最新日期。

### 为什么运行比较慢？

脚本每次请求前会等待 2-4 秒，避免过于频繁调用 API。每个主题最多翻 20 页，如果连续 5 页没有新的 UTD24 / FT50 命中文献，就会停止该主题。
